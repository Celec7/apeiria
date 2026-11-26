"""Translate Satori channel messages and confirmed sends into detached facts."""

import asyncio
import json
from typing import Any

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event
from nonebot.adapters.satori import Bot, Message
from nonebot.adapters.satori.element import parse
from nonebot.adapters.satori.event import MessageCreatedEvent
from nonebot.adapters.satori.message import Text
from nonebot.adapters.satori.models import Channel, ChannelType, MessageObject
from nonebot.matcher import current_event
from nonebot.utils import DataclassEncoder
from pydantic import TypeAdapter

from apeiria.messaging.native import capture
from apeiria.messaging.native.observation import snapshot
from apeiria.messaging.ports import ChannelCatalog
from apeiria.messaging.types import ChannelKey, Identity, NewMessage, Segment
from apeiria.platforms.values import SceneRef

__all__ = ["channel", "details", "outgoing"]
PARTS = TypeAdapter(tuple[Segment, ...])
LOOKUP_TIMEOUT = 5


def channel(bot: Bot, value: Channel, *, parent: str = "") -> ChannelKey:
    """Use actual native channel IDs and retain a supplied guild or channel parent."""
    private = value.type == ChannelType.DIRECT
    return ChannelKey(
        platform="satori." + bot.platform,
        bot=bot.self_id,
        kind="private" if private else "channel",
        target=value.id,
        parent="" if private else parent or value.parent_id or "",
    )


def _parts(message: Message) -> tuple[Segment, ...]:
    """Preserve native attributes and nested elements without retaining SDK objects."""

    def encode(value: Message) -> list[dict[str, Any]]:
        """Detach child elements inside their parent's generic data object."""
        result = []
        for part in value:
            data = dict(part.data)
            if isinstance(part, Text):
                data["styles"] = [
                    {"start": start, "end": end, "tags": tags}
                    for (start, end), tags in sorted(part.data["styles"].items())
                ]
            if part.children:
                data["children"] = encode(part.children)
            result.append({"type": part.type, "data": data})
        return result

    return PARTS.validate_json(json.dumps(encode(message), cls=DataclassEncoder))


def _reply(message: Message) -> str | None:
    """Read a native quote identity without resolving its content."""
    quotes = message["quote"]
    value = quotes[0].data.get("id") if quotes else None
    return str(value) if value is not None else None


def scene(bot: BaseBot, event: Event) -> SceneRef | None:
    """Project Satori's physical channel instead of a direct-message peer."""
    from nonebot.adapters.satori.models import ChannelType

    if not isinstance(bot, Bot) or not isinstance(event, MessageCreatedEvent):
        return None
    private = event.channel.type == ChannelType.DIRECT
    parent = (
        ""
        if private
        else event.guild.id
        if event.guild
        else event.channel.parent_id or ""
    )
    return SceneRef("private" if private else "channel", event.channel.id, parent)


def details(bot: BaseBot, event: Event) -> capture.Details | None:
    """Keep creation-only policy, actual channel IDs and native Satori structures."""
    if not isinstance(bot, Bot) or not isinstance(event, MessageCreatedEvent):
        return None
    own = event.user.id == bot.get_self_id()
    key = channel(bot, event.channel, parent=event.guild.id if event.guild else "")
    member = event.member
    member_matches_user = member is not None and (
        member.user is None or member.user.id == event.user.id
    )
    card = member.nick if member_matches_user and member.nick else None
    roles = (
        tuple(role.name or role.id for role in member.roles)
        if member_matches_user
        else ()
    )
    from nonebot_plugin_uninfo import Scene, SceneType

    scene_type = {
        ChannelType.DIRECT: SceneType.PRIVATE,
        ChannelType.TEXT: SceneType.CHANNEL_TEXT,
        ChannelType.VOICE: SceneType.CHANNEL_VOICE,
        ChannelType.CATEGORY: SceneType.CHANNEL_CATEGORY,
    }[event.channel.type]
    return capture.Details(
        scene=Scene(
            key.target,
            scene_type,
            parent=Scene(
                key.parent,
                SceneType.GUILD if event.guild else SceneType.CHANNEL_CATEGORY,
            )
            if key.parent
            else None,
        ),
        sender_name=card or event.user.nick or event.user.name,
        sender_nickname=event.user.name or event.user.nick,
        platform_role="roles=" + ",".join(roles) if roles else None,
        sender_bot_confirmed=event.user.is_bot is True,
        recipient=Identity(id=bot.get_self_id(), kind="bot")
        if key.kind == "private" and not own
        else Identity(id=key.target, kind="channel"),
        segments=_parts(event.original_message),
        reply_to=_reply(event.original_message),
        sent_at_ms=int(event.timestamp.timestamp() * 1000),
        observation=snapshot(
            "event",
            event.model_dump(
                mode="json", exclude={"_message", "original_message", "reply"}
            ),
        ),
    )


async def outgoing(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    messages: ChannelCatalog,
) -> tuple[NewMessage, ...]:
    """Observe confirmed native sends with bounded channel metadata resolution."""
    if not isinstance(bot, Bot):
        return ()
    if api == "user_channel_create" and isinstance(result, Channel):
        await messages.ensure_channel(channel(bot, result))
        return ()
    if api != "message_create":
        return ()
    if (
        not isinstance(result, list)
        or not result
        or any(not isinstance(item, MessageObject) or not item.id for item in result)
    ):
        message = "Satori send returned no confirmed message identities"
        raise ValueError(message)
    identity = data.get("channel_id")
    if not isinstance(identity, str) or not identity:
        message = "Satori send has no channel identity"
        raise ValueError(message)
    key = await _destination(bot, identity, result, messages)
    values = []
    observed = snapshot(
        "api",
        {
            "api": api,
            "request": data,
            "result": [item.model_dump(mode="json") for item in result],
        },
    )
    for item in result:
        if item.channel and item.channel.id != identity:
            message = "Satori send returned a different channel"
            raise ValueError(message)
        if (
            item.channel
            and channel(
                bot, item.channel, parent=item.guild.id if item.guild else key.parent
            )
            != key
        ):
            reason = "Satori send returned a different parent scene"
            raise ValueError(reason)
        content = (
            item.content
            if "content" in item.model_fields_set
            else data.get("content", "")
        )
        message = Message.from_satori_element(parse(content))
        values.append(
            capture.outgoing(
                channel=key,
                text=message.extract_plain_text(),
                sender=Identity(
                    id=bot.get_self_id(),
                    kind="bot",
                    name=bot.self_info.name or bot.self_info.nick,
                ),
                recipient=Identity(id=identity, kind="channel"),
                segments=_parts(message),
                reply_to=_reply(message),
                external_id=item.id,
                sent_at_ms=int(item.created_at.timestamp() * 1000)
                if item.created_at
                else None,
                observation=observed,
            )
        )
    return tuple(values)


async def confirm(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    *,
    catalog: ChannelCatalog,
) -> tuple[NewMessage, ...] | None:
    """Return Satori's confirmed facts through the shared boundary."""
    if api not in {"message_create", "user_channel_create"}:
        return None
    values = await outgoing(bot, api, data, result, catalog)
    return values if api == "message_create" else None


async def _destination(
    bot: Bot, identity: str, result: list[MessageObject], messages: ChannelCatalog
) -> ChannelKey:
    """Resolve channel metadata without borrowing an unrelated ambient event."""
    try:
        event = current_event.get()
    except LookupError:
        event = None
    if (
        isinstance(event, MessageCreatedEvent)
        and event.channel.id == identity
        and event.login.platform == bot.platform
        and event.login.user
        and event.login.user.id == bot.get_self_id()
    ):
        return channel(bot, event.channel, parent=event.guild.id if event.guild else "")
    for item in result:
        if item.channel:
            return channel(
                bot, item.channel, parent=item.guild.id if item.guild else ""
            )
    stored = await messages.channels(
        "satori." + bot.platform, bot=bot.self_id, target=identity, limit=2
    )
    if len(stored) == 1 and stored[0].kind == "private":
        return ChannelKey.model_validate(
            stored[0].model_dump(exclude={"id", "last_seq"})
        )
    async with asyncio.timeout(LOOKUP_TIMEOUT):
        value = await bot.channel_get(channel_id=identity)
    if value.id != identity:
        reason = "Satori channel lookup returned a different destination"
        raise ValueError(reason)
    return channel(bot, value)


async def incoming_recall(
    bot: BaseBot, event: Event, messages: object
) -> tuple[object, ...]:
    """Use the same Satori physical channel address as message creation."""
    from nonebot.adapters.satori import Bot as NativeBot
    from nonebot.adapters.satori.event import MessageDeletedEvent

    from apeiria.messaging.adapters.recall_support import locate
    from apeiria.messaging.native.observation import snapshot
    from apeiria.messaging.types import NewRecall

    if not isinstance(bot, NativeBot) or not isinstance(event, MessageDeletedEvent):
        return ()
    if (
        event.login.platform != bot.platform
        or event.login.user is None
        or event.login.user.id != bot.get_self_id()
    ):
        return ()
    key = channel(bot, event.channel, parent=event.guild.id if event.guild else "")
    fact = NewRecall(
        channel=key,
        external_id=event.message.id,
        operator=str(event.operator.id) if event.operator else None,
        occurred_at_ms=int(event.timestamp.timestamp() * 1000),
        observation=snapshot(
            "event", event.model_dump(mode="python", exclude_unset=True)
        ),
    )
    keys = await locate(
        messages,
        fact.channel.platform,
        fact.channel.bot,
        fact.external_id,
        target=fact.channel.target,
    )
    return tuple(
        fact.model_copy(update={"channel": key})
        for key in dict.fromkeys((fact.channel, *keys))
    )


async def outgoing_recall(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    messages: object,
) -> tuple[object, ...]:
    """Observe one confirmed Satori deletion by physical channel."""
    from apeiria.messaging.adapters.base import message_id
    from apeiria.messaging.adapters.recall_support import locate
    from apeiria.messaging.native.observation import snapshot
    from apeiria.messaging.types import NewRecall

    if result not in (None, {}) or api != "message_delete":
        return ()
    identity = message_id(data.get("message_id"))
    target = message_id(data.get("channel_id"))
    native_platform = getattr(bot, "platform", None)
    if identity is None or target is None or not isinstance(native_platform, str):
        return ()
    keys = await locate(
        messages,
        "satori." + native_platform,
        bot.self_id,
        identity,
        target=target,
    )
    if not keys:
        return ()
    observed = snapshot("api", {"api": api, "request": data, "result": result})
    return tuple(
        NewRecall(channel=key, external_id=identity, observation=observed)
        for key in keys
    )
