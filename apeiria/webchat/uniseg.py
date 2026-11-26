"""Convert WebChat messages and targets through UniSeg's adapter entry point."""

from collections.abc import AsyncIterator, Awaitable, Callable
from enum import StrEnum
from pathlib import Path
from typing import Any, cast, override

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event as BaseEvent
from nonebot.adapters import Message as BaseMessage
from nonebot_plugin_alconna.uniseg.builder import MessageBuilder, build
from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed, SupportAdapter
from nonebot_plugin_alconna.uniseg.exporter import MessageExporter, export
from nonebot_plugin_alconna.uniseg.loader import BaseLoader
from nonebot_plugin_alconna.uniseg.segment import At, File, Image, Reply, Text
from nonebot_plugin_alconna.uniseg.target import Target, TargetFetcher

from apeiria.webchat.bot import Bot
from apeiria.webchat.event import Event
from apeiria.webchat.message import Message, MessageSegment


class _Adapter(StrEnum):
    """Supply the named value required by UniSeg's external adapter loader."""

    webchat = "WebChat"


class _Target(Target):
    """Retain WebChat routing when restoring a custom-adapter target."""

    @classmethod
    @override
    def load(cls, data: dict[str, Any]) -> _Target:
        """Restore custom names without coercing or impersonating a built-in enum."""
        values = data.copy()
        adapter = values.pop("adapter", None)
        scope = values.pop("scope", None)
        platforms = values.pop("platforms", None)
        if adapter != "WebChat" or scope is not None or platforms:
            reason = "WebChat 通用目标的平台身份不匹配"
            raise ValueError(reason)
        return cls(adapter="WebChat", **values)


class Builder(MessageBuilder[MessageSegment]):
    """Preserve text and stored media references in universal messages."""

    @classmethod
    def get_adapter(cls) -> SupportAdapter:
        """Identify the external adapter without impersonating a built-in one."""
        return cast("SupportAdapter", _Adapter.webchat)

    @build("image", "file")
    def media(self, seg: MessageSegment) -> Image | File:
        """Retain local attachment identities without downloading their content."""
        media = Image if seg.type == "image" else File
        arguments: dict[str, Any] = {"name": seg.data.get("name", seg.type)}
        if isinstance(seg.data.get("media_type"), str):
            arguments["mimetype"] = seg.data["media_type"]
        if isinstance(seg.data.get("id"), str):
            arguments["id"] = seg.data["id"]
        elif isinstance(seg.data.get("file"), bytes):
            arguments["raw"] = seg.data["file"]
        elif isinstance(seg.data.get("file"), Path):
            arguments["path"] = seg.data["file"]
        else:
            reason = "WebChat 媒体没有可用附件标识或本地内容"
            raise SerializeFailed(reason)
        return media(**arguments)

    @build("at")
    def at(self, seg: MessageSegment) -> At:
        """Convert a user mention while retaining its literal platform identity."""
        return At("user", str(seg.data["id"]))

    @build("reply")
    def reply(self, seg: MessageSegment) -> Reply:
        """Convert a conversation-scoped persisted message reference."""
        return Reply(str(seg.data["id"]))

    @override
    async def extract_reply(self, event: BaseEvent, bot: BaseBot) -> Reply | None:
        """Recover reply context after the native adapter strips command prefixes."""
        return (
            Reply(event.reply_to, msg=event.reply_message)
            if isinstance(event, Event) and event.reply_to
            else None
        )


class Exporter(MessageExporter[Message]):
    """Send universal messages through native persistence and API hooks."""

    @classmethod
    def get_adapter(cls) -> SupportAdapter:
        """Return the same external name used by the entry-point loader."""
        return Builder.get_adapter()

    def get_message_type(self) -> type[Message]:
        """Return WebChat's native message container."""
        return Message

    def get_message_id(self, event: BaseEvent) -> str:
        """Expose the committed input identity to UniSeg dependencies."""
        if not isinstance(event, Event):
            reason = "WebChat 需要自己的消息事件"
            raise TypeError(reason)
        return str(event.message_id)

    @override
    def get_target(self, event: BaseEvent, bot: BaseBot | None = None) -> Target:
        """Describe the explicit bot and conversation without a platform alias."""
        if not isinstance(event, Event):
            reason = "WebChat 需要自己的消息事件"
            raise TypeError(reason)
        return _Target(
            event.channel.target,
            private=event.channel.kind == "private",
            adapter="WebChat",
            self_id=event.self_id,
        )

    @export
    async def text(self, seg: Text, _bot: BaseBot | None) -> MessageSegment:
        """Keep universal text literal in the native adapter."""
        return MessageSegment.text(seg.text)

    @export
    async def at(self, seg: At, _bot: BaseBot | None) -> MessageSegment:
        """Export user mentions without inventing roles, channels or everyone tags."""
        if seg.flag != "user":
            reason = "WebChat 仅支持提及用户"
            raise SerializeFailed(reason)
        return MessageSegment.at(seg.target)

    @export
    async def reply(self, seg: Reply, _bot: BaseBot | None) -> MessageSegment:
        """Validate the referenced message at the native send boundary."""
        return MessageSegment.reply(seg.id)

    def get_reply(self, mid: Any) -> Reply:
        """Convert a successful native send result into a universal reply reference."""
        if not isinstance(mid, dict) or not isinstance(mid.get("message_id"), str):
            reason = "WebChat 发送结果没有消息标识"
            raise SerializeFailed(reason)
        return Reply(mid["message_id"])

    @export
    async def media(self, seg: Image | File, _bot: BaseBot | None) -> MessageSegment:
        """Export local content or stable references without implicit URL fetching."""
        if seg.raw is not None:
            source = seg.raw_bytes
        elif seg.path is not None:
            source = Path(seg.path)
        elif seg.id is not None:
            source = seg.id
        else:
            reason = "WebChat 通用媒体仅支持本地内容或附件标识"
            raise SerializeFailed(reason)
        construct = (
            MessageSegment.image if isinstance(seg, Image) else MessageSegment.file
        )
        return construct(source, name=seg.name)

    async def send_to(
        self,
        target: Target | BaseEvent,
        bot: BaseBot,
        message: BaseMessage,
        **kwargs: Any,
    ) -> dict[str, str]:
        """Send to native events or explicit existing private and group targets."""
        if not isinstance(bot, Bot):
            reason = "WebChat 需要自己的 Bot"
            raise TypeError(reason)
        if isinstance(target, Event):
            return await bot.send(target, message, **kwargs)
        if not isinstance(target, Target):
            reason = "WebChat 需要自己的事件或通用发送目标"
            raise TypeError(reason)
        if (
            target.channel
            or target.parent_id
            or target.adapter not in {None, "WebChat"}
            or target.self_id not in {None, bot.self_id}
            or target.scope is not None
            or target.extra.get("platforms")
            or kwargs
        ):
            reason = "WebChat 通用发送目标或选项不受支持"
            raise SerializeFailed(reason)
        if target.private:
            return await bot.send_private(target.id, message)
        return await bot.send_group(target.id, message)


class Fetcher(TargetFetcher):
    """Discover existing WebChat destinations without retaining stale target lists."""

    @classmethod
    def get_adapter(cls) -> SupportAdapter:
        """Return the custom adapter name used by UniSeg discovery."""
        return Builder.get_adapter()

    async def fetch(
        self, bot: BaseBot, target: Target | None = None
    ) -> AsyncIterator[Target]:
        """Read bounded owner pages or resolve one exact private or group target."""
        from apeiria.webchat.adapter import Adapter

        if not isinstance(bot, Bot) or not isinstance(bot.adapter, Adapter):
            reason = "WebChat 目标查询需要自己的 Bot 和 Adapter"
            raise TypeError(reason)
        if target is not None and (target.channel or target.parent_id):
            return
        for kind in ("private", "group"):
            if target is not None and target.private != (kind == "private"):
                continue
            after = ""
            while page := await bot.adapter.chat.conversations(
                kind=kind, target=target.id if target else None, after=after
            ):
                for channel in page:
                    yield _Target(
                        channel.id,
                        private=channel.kind == "private",
                        self_id=bot.self_id,
                        adapter="WebChat",
                    )
                after = page[-1].id

    @override
    def get_selector(self, bot: BaseBot) -> Callable[[Target], Awaitable[bool]]:
        """Resolve current shared destinations after users create them at runtime."""

        async def select(target: Target) -> bool:
            """Check current destination existence instead of a ten-minute snapshot."""
            async for available in self.fetch(bot, target):
                if target.verify(available):
                    return True
            return False

        return select


class Loader(BaseLoader):
    """Expose external builders and exporters through UniSeg's discovery API."""

    def get_adapter(self) -> SupportAdapter:
        """Return the native adapter name used as UniSeg's lookup key."""
        return Builder.get_adapter()

    def get_builder(self) -> Builder:
        """Create the native-to-universal message converter."""
        return Builder()

    def get_exporter(self) -> Exporter:
        """Create the universal-to-native message sender."""
        return Exporter()

    def get_fetcher(self) -> Fetcher:
        """Expose native destination discovery to UniSeg's standard hooks."""
        return Fetcher()
