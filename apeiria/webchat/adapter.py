"""Bridge durable debug input and plugin replies through native NoneBot APIs."""

import asyncio
import os
import stat
from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path
from typing import Any, Literal

from nonebot.adapters import Adapter as BaseAdapter
from nonebot.adapters import Bot as BaseBot
from nonebot.drivers import Driver
from nonebot.message import handle_event
from pydantic import BaseModel, ConfigDict, Field, model_validator

from apeiria.db import DbWriteGate
from apeiria.messaging import (
    MAX_CURSOR,
    AttachmentStore,
    ChannelKey,
    Identity,
    MessageService,
    Segment,
)
from apeiria.messaging import Message as StoredMessage
from apeiria.messaging.attachments import Attachment, AttachmentError
from apeiria.messaging.native.capture import outgoing
from apeiria.messaging.native.observation import snapshot
from apeiria.webchat.bot import Bot
from apeiria.webchat.chat import Chat
from apeiria.webchat.event import Event
from apeiria.webchat.message import Message, MessageSegment
from apeiria.webchat.types import BOT_ID, ChatError

MAX_ID_LENGTH = 128


class _Part(BaseModel):
    """Validate native API parts before converting material to stored JSON."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["text", "image", "file", "at", "reply"]
    data: dict[str, Any]


class _Reply(BaseModel):
    """Validate the concrete reply API supported by the debug adapter."""

    model_config = ConfigDict(extra="forbid")
    channel_id: int | None = Field(default=None, ge=1)
    user_id: str | None = Field(default=None, min_length=1, max_length=128)
    group_id: str | None = Field(default=None, min_length=1, max_length=128)
    text: str = Field(max_length=65536)
    segments: tuple[_Part, ...] = Field(default=(), max_length=4096)

    @model_validator(mode="after")
    def destination(self) -> _Reply:
        """Require one explicit channel, private user or group destination."""
        if (
            sum(
                value is not None
                for value in (self.channel_id, self.user_id, self.group_id)
            )
            != 1
        ):
            reason = "WebChat 发送需要会话、私聊用户或群标识之一"
            raise ValueError(reason)
        return self


class Adapter(BaseAdapter):
    """Own one connected debug Bot without an additional framework runtime."""

    def __init__(
        self,
        driver: Driver,
        *,
        messages: MessageService,
        gate: DbWriteGate,
        attachments: AttachmentStore,
        shutdown_timeout: float = 30,
        dispatch_timeout: float = 300,
        **kwargs: Any,
    ) -> None:
        """Bind message persistence and native connection lifecycle hooks."""
        super().__init__(driver, **kwargs)
        self._messages = messages
        self._attachments = attachments
        self.chat = Chat(
            gate,
            messages,
            attachments,
            self.receive,
            shutdown_timeout=shutdown_timeout,
            dispatch_timeout=dispatch_timeout,
        )
        self.bot = Bot(self, BOT_ID)
        self.on_ready(self.connect)
        driver.on_shutdown(self.disconnect)

    @classmethod
    def get_name(cls) -> str:
        """Return the native adapter name used by plugin permissions."""
        return "WebChat"

    async def connect(self) -> None:
        """Register the debug bot with the native driver at startup."""
        self.bot_connect(self.bot)

    async def disconnect(self) -> None:
        """Release the native connection if startup reached bot registration."""
        if self.bot.self_id in self.bots:
            self.bot_disconnect(self.bot)

    async def receive(self, message: StoredMessage) -> None:
        """Dispatch only committed WebChat input through native event processing."""
        if self.bot.self_id not in self.bots:
            reason = "WebChat Bot 尚未连接"
            raise RuntimeError(reason)
        if (
            message.channel.platform != "webchat"
            or message.channel.bot != self.bot.self_id
            or message.channel.kind not in {"private", "group"}
            or message.channel.parent
            or message.direction != "in"
        ):
            reason = "WebChat 只能分发自己的输入消息"
            raise ValueError(reason)
        event = Event(
            message_id=message.id,
            channel_id=message.channel_id,
            channel=message.channel,
            messaging_ref=message.ref,
            self_id=BOT_ID,
            time=message.created_at_ms // 1000,
            message=_message(message),
            reply_to=message.reply_to,
        )
        if message.reply_to is not None:
            reference = await self._messages.get(int(message.reply_to))
            if (
                reference is not None
                and reference.channel_id == message.channel_id
                and not reference.cleared
            ):
                event.reply_message = _message(reference)
            event.to_me = (
                reference is not None
                and reference.channel_id == message.channel_id
                and reference.sender == self.bot.self_id
                and reference.direction == "out"
            )
        event.message = Message(part for part in event.message if part.type != "reply")
        addressed = False
        while (
            event.message
            and event.message[0].type == "at"
            and event.message[0].data.get("id") == self.bot.self_id
        ):
            event.message.pop(0)
            addressed = True
        if addressed and event.message and event.message[0].is_text():
            event.message[0].data["text"] = event.message[0].data["text"].lstrip()
        await handle_event(self.bot, event)

    async def _call_api(self, bot: BaseBot, api: str, **data: Any) -> dict[str, str]:
        """Persist supported message parts and reject unsupported platform APIs."""
        if api != "send_message":
            reason = f"WebChat 不支持 API: {api}"
            raise NotImplementedError(reason)
        request = _Reply.model_validate(data)
        if request.channel_id is not None:
            conversation = await self.chat.from_channel(request.channel_id)
        else:
            identity = (
                request.user_id if request.user_id is not None else request.group_id
            )
            assert identity is not None
            conversation = await self.chat.get(identity)
            if conversation is not None and conversation.kind != (
                "private" if request.user_id is not None else "group"
            ):
                reason = "WebChat 对话模式与发送目标不一致"
                raise ChatError(reason)
        if conversation is None or bot.self_id != BOT_ID:
            reason = "WebChat 回复对话不存在或不属于当前机器人"
            raise ChatError(reason)
        channel = conversation.key
        segments = await self._segments(
            request.segments, request.text, conversation.channel_id
        )
        recorded = await self._messages.record(
            outgoing(
                channel=channel,
                text=request.text,
                sender=Identity(id=bot.self_id, kind="bot", name="WebChat"),
                recipient=Identity(
                    id=channel.target,
                    kind="group" if channel.kind == "group" else "user",
                ),
                reply_to=next(
                    (str(part.data["id"]) for part in segments if part.type == "reply"),
                    None,
                ),
                observation=snapshot("api", {"api": api, "request": data}),
                segments=segments,
            )
        )
        return {"message_id": str(recorded.message.id)}

    async def _segments(
        self, parts: tuple[_Part, ...], text: str, channel_id: int
    ) -> tuple[Segment, ...]:
        """Validate replies and normalize their attachment metadata."""
        projection = ""
        links: dict[int, Segment] = {}
        if sum(part.type == "reply" for part in parts) > 1:
            reason = "WebChat 只支持一个回复引用"
            raise ChatError(reason)
        for index, part in enumerate(parts):
            if part.type == "text":
                if not isinstance(part.data.get("text"), str):
                    reason = "WebChat 正文消息段无效"
                    raise ValueError(reason)
                projection += part.data["text"]
            elif part.type in {"at", "reply"}:
                links[index] = await self._link(part, channel_id)
        if parts and projection != text:
            reason = "WebChat 回复正文与消息段不一致"
            raise ValueError(reason)
        result: list[Segment] = []
        for index, part in enumerate(parts):
            if part.type == "text":
                result.append(Segment(type="text", data={"text": part.data["text"]}))
            elif part.type in {"at", "reply"}:
                result.append(links[index])
            else:
                value = await self._attachment(part)
                result.append(
                    Segment(
                        type=part.type,
                        data={
                            "id": value.id,
                            "name": value.name,
                            "size": value.size,
                            "media_type": value.media_type,
                        },
                    )
                )
        return tuple(result)

    async def _link(self, part: _Part, channel_id: int) -> Segment:
        """Validate a mention or resolve one same-conversation message identity."""
        identity = part.data.get("id")
        if (
            not isinstance(identity, str)
            or not identity
            or len(identity) > MAX_ID_LENGTH
        ):
            reason = "WebChat 提及或回复标识无效"
            raise ChatError(reason)
        if part.type == "reply":
            reference = None
            if identity.isascii() and identity.isdecimal():
                if (
                    len(identity) <= len(str(MAX_CURSOR))
                    and 1 <= int(identity) <= MAX_CURSOR
                ):
                    reference = await self._messages.get(int(identity))
            else:
                channel = await self._messages.get_channel(channel_id)
                if channel is not None:
                    key = ChannelKey(
                        platform=channel.platform,
                        bot=channel.bot,
                        kind=channel.kind,
                        target=channel.target,
                        parent=channel.parent,
                    )
                    for direction in ("in", "out"):
                        reference = await self._messages.find(
                            key, direction=direction, external_id=identity
                        )
                        if reference is not None:
                            break
            if reference is None or reference.channel_id != channel_id:
                reason = "回复引用不属于当前 WebChat 会话"
                raise ChatError(reason)
            identity = str(reference.id)
        return Segment(type=part.type, data={"id": identity})

    async def _attachment(self, part: _Part) -> Attachment:
        """Resolve identities or publish trusted plugin material."""
        if isinstance(part.data.get("id"), str) and "file" not in part.data:
            value = await self._attachments.read(part.data["id"])
            if part.type == "image" and not value.media_type.startswith("image/"):
                reason = "该附件不是可显示的图片"
                raise AttachmentError(reason)
            return value
        source = part.data.get("file")
        name = part.data.get("name")
        if (
            not isinstance(source, (bytes, Path))
            or "id" in part.data
            or not isinstance(name, str)
        ):
            reason = "WebChat 附件需要稳定标识、bytes 或 Path 和文件名"
            raise ValueError(reason)
        async with aclosing(_chunks(source)) as chunks:
            return await self._attachments.stage(
                chunks, name, image=part.type == "image"
            )


def _message(value: StoredMessage) -> Message:
    """Convert one detached fact into native parts without sharing mutable data."""
    return (
        Message([MessageSegment(part.type, dict(part.data)) for part in value.segments])
        if value.segments
        else Message(value.text)
    )


async def _chunks(source: bytes | Path) -> AsyncGenerator[bytes]:
    """Read bounded bytes or regular files without treating URLs or strings as paths."""
    size = 65536
    if isinstance(source, bytes):
        for offset in range(0, len(source), size):
            yield source[offset : offset + size]
            await asyncio.sleep(0)
        return
    descriptor = os.open(source, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            reason = "WebChat 附件只支持普通文件"
            raise ValueError(reason)
        while chunk := handle.read(size):
            yield chunk
            await asyncio.sleep(0)
