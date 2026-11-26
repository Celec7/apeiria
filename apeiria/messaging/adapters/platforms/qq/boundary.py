"""Decode native QQ messages and send confirmations at the protocol boundary."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.base import Confirmation
from apeiria.messaging.adapters.base import message_id as base_message_id
from apeiria.messaging.types import Identity, Observation, Segment

if TYPE_CHECKING:
    from nonebot.adapters import Bot as BaseBot
    from nonebot.adapters import Event
    from nonebot.adapters.qq.message import Message as NativeMessage

    from apeiria.messaging.native.capture import Details
    from apeiria.messaging.ports import ProfileWriter
    from apeiria.messaging.types import Message as StoredMessage


def details(bot: BaseBot, event: Event) -> Details:
    """Project QQ's event-provided group role and explicit Bot indicator."""
    from nonebot.adapters.qq import Bot
    from nonebot.adapters.qq.event import (
        C2CMessageCreateEvent,
        GroupMessageCreateEvent,
        GuildMessageEvent,
    )

    from apeiria.messaging.native.capture import Details

    if not isinstance(bot, Bot):
        return Details()
    if isinstance(event, C2CMessageCreateEvent):
        message = event.get_message()
        return Details(
            sender_name=event.author.username,
            sender_avatar=getattr(event.author, "avatar", None),
            sent_at_ms=_timestamp(event.timestamp),
            segments=_segments(event, message),
        )
    if isinstance(event, GroupMessageCreateEvent):
        message = event.get_message()
        return Details(
            sender_name=event.author.username,
            sender_nickname=getattr(event.author, "member_nickname", None),
            sender_avatar=getattr(event.author, "avatar", None),
            platform_role=event.author.member_role,
            sender_bot_confirmed=event.author.bot is True,
            recipient=Identity(id=event.group_openid, kind="group"),
            sent_at_ms=_timestamp(event.timestamp),
            segments=_segments(event, message),
        )
    if isinstance(event, GuildMessageEvent):
        member = event.member
        role = ",".join(member.roles) if member and member.roles else None
        reference = event.message_reference
        reply = reference.message_id if reference is not None else None
        return Details(
            sender_name=event.author.username,
            sender_nickname=member.nick if member is not None else None,
            sender_avatar=event.author.avatar,
            platform_role=role,
            sender_bot_confirmed=event.author.bot is True,
            recipient=Identity(id=event.channel_id, kind="channel"),
            sent_at_ms=_timestamp(event.timestamp),
            reply_to=reply,
            segments=_segments(event, event.get_message()),
        )
    return Details()


def _timestamp(value: object) -> int | None:
    """Normalize QQ's RFC3339 and native datetime timestamps to milliseconds."""
    if isinstance(value, datetime):
        return int(value.timestamp() * 1000)
    if isinstance(value, str) and value:
        try:
            return int(datetime.fromisoformat(value).timestamp() * 1000)
        except ValueError:
            return None
    return None


def _segments(event: Event, message: NativeMessage) -> tuple[Segment, ...]:
    """Attach QQ's rich attachment metadata to persisted segment JSON."""
    from apeiria.messaging.native import capture

    values = capture.parts(message)
    attachments = getattr(event, "attachments", None)
    if isinstance(attachments, list):
        by_url = {
            value.url: value
            for value in attachments
            if isinstance(getattr(value, "url", None), str)
        }
        enriched: list[Segment] = []
        for part in values:
            current = part
            attachment = by_url.get(part.data.get("url"))
            if attachment is not None:
                data = {**part.data, **attachment.model_dump(exclude_none=True)}
                current = part.model_copy(update={"data": data})
            enriched.append(current)
        values = tuple(enriched)
    result: list[Segment] = list(values)
    ark = getattr(event, "ark_data", None)
    if isinstance(ark, dict):
        result.append(Segment(type="ark", data={"ark": ark}))
    elements = getattr(event, "msg_elements", None)
    if isinstance(elements, list) and elements:
        result.append(
            Segment(
                type="msg_elements",
                data={
                    "elements": [
                        element.model_dump(mode="json")
                        if hasattr(element, "model_dump")
                        else element
                        for element in elements
                    ]
                },
            )
        )
    return tuple(result)


def message_id(bot: BaseBot, event: Event) -> str | None:
    """Read QQ's native message identity directly from its event."""
    from nonebot.adapters.qq.event import MessageEvent

    del bot
    if not isinstance(event, MessageEvent):
        return None
    value = getattr(event, "id", None)
    return str(value) if value else None


def quote_reference(observations: Iterable[Observation]) -> str | None:
    """Read the REFIDX token required by QQ's message_reference field."""
    for observation in observations:
        payload = observation.payload
        if payload is None:
            continue
        if observation.kind == "event":
            scene = payload.get("message_scene")
            ext = scene.get("ext") if isinstance(scene, dict) else None
            if isinstance(ext, list):
                for item in ext:
                    if not isinstance(item, str):
                        continue
                    name, separator, value = item.partition("=")
                    if name == "msg_idx" and separator and value:
                        return value
            direct = payload.get("msg_idx")
            if isinstance(direct, str) and direct:
                return direct
            continue
        result = payload.get("result")
        ext_info = result.get("ext_info") if isinstance(result, dict) else None
        reference = ext_info.get("ref_idx") if isinstance(ext_info, dict) else None
        if isinstance(reference, str) and reference:
            return reference
    return None


def outgoing(api: str, data: dict[str, Any], result: Any) -> tuple[Confirmation, ...]:
    """Retain QQ C2C/group confirmations and native structured request fields."""
    from nonebot.adapters.qq import Message, MessageSegment
    from nonebot.adapters.qq.models import (
        Message as GuildMessage,
    )
    from nonebot.adapters.qq.models import (
        PostC2CMessagesReturn,
        PostGroupMessagesReturn,
    )
    from nonebot_plugin_uninfo import Scene, SceneType

    if isinstance(result, GuildMessage):
        identity = base_message_id(result.id)
        target = base_message_id(result.channel_id)
        if identity is None or target is None:
            return ()
        reference = result.message_reference
        return (
            Confirmation(
                Scene(
                    target,
                    SceneType.CHANNEL_TEXT,
                    parent=Scene(result.guild_id, SceneType.GUILD),
                ),
                Message.from_guild_message(result),
                identity,
                sent_at_ms=_timestamp(result.timestamp),
                reply_to=reference.message_id if reference is not None else None,
                recipient=Identity(id=target, kind="channel"),
            ),
        )
    if not isinstance(result, (PostC2CMessagesReturn, PostGroupMessagesReturn)):
        return ()
    identity = base_message_id(result.id)
    if identity is None:
        return ()
    private = api == "post_c2c_messages"
    target = base_message_id(data.get("openid" if private else "group_openid"))
    if target is None:
        reason = "QQ send has no explicit destination"
        raise ValueError(reason)
    message = Message(data.get("content") or "")
    for name in (
        "markdown",
        "keyboard",
        "ark",
        "embed",
        "prompt_keyboard",
        "action_button",
    ):
        value = data.get(name)
        if value is not None:
            message += getattr(MessageSegment, name)(value)
    reference = data.get("message_reference")
    if reference is not None:
        message += MessageSegment.reference(reference)
    return (
        Confirmation(
            Scene(target, SceneType.PRIVATE if private else SceneType.GROUP),
            message,
            identity,
            sent_at_ms=int(result.timestamp.timestamp() * 1000)
            if result.timestamp
            else None,
            reply_to=str(reference.message_id) if reference is not None else None,
        ),
    )


async def incoming_recall(
    bot: BaseBot, event: Event, messages: object
) -> tuple[object, ...]:
    """Record guild message deletions with their actual channel scope."""
    from nonebot.adapters.qq.event import MessageDeleteEvent
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.adapters.recall_support import fact

    del messages
    if not isinstance(event, MessageDeleteEvent):
        return ()
    value = event.message
    scene = Scene(
        value.channel_id,
        SceneType.CHANNEL_TEXT,
        parent=Scene(value.guild_id, SceneType.GUILD),
    )
    return (
        fact(
            bot,
            event,
            scene,
            value.id,
            operator=event.op_user.id,
            occurred_at_ms=_timestamp(value.timestamp),
        ),
    )


async def outgoing_recall(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    messages: object,
) -> tuple[object, ...]:
    """Record confirmed QQ deletions only within their known native scope."""
    from apeiria.messaging.adapters.recall_support import locate
    from apeiria.messaging.native.observation import snapshot
    from apeiria.messaging.types import NewRecall

    target_key = {
        "delete_message": "channel_id",
        "delete_group_message": "group_openid",
        "delete_c2c_message": "openid",
    }.get(api)
    if result not in (None, {}) or target_key is None:
        return ()
    identity = base_message_id(data.get("message_id"))
    target = base_message_id(data.get(target_key))
    if identity is None or target is None:
        return ()
    keys = await locate(messages, "qq", bot.self_id, identity, target=target)
    if not keys:
        return ()
    observed = snapshot("api", {"api": api, "request": data, "result": result})
    return tuple(
        NewRecall(channel=key, external_id=identity, observation=observed)
        for key in keys
    )


def interaction_incoming(bot: BaseBot, event: Event) -> tuple[object, ...]:
    """Record guild message reactions without inventing group reactions."""
    from nonebot.adapters.qq import Bot as NativeBot
    from nonebot.adapters.qq.event import (
        MessageReactionAddEvent,
        MessageReactionRemoveEvent,
    )
    from nonebot.adapters.qq.models import ReactionTargetType
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.native.session import channel
    from apeiria.messaging.types import NewInteraction

    if not isinstance(bot, NativeBot) or not isinstance(
        event, (MessageReactionAddEvent, MessageReactionRemoveEvent)
    ):
        return ()
    target = event.target
    if str(target.type) not in {
        str(ReactionTargetType.MESSAGE),
        str(ReactionTargetType.MESSAGE.value),
    }:
        return ()
    reaction = (
        "qq:" + event.emoji.id if event.emoji.type == 1 else "emoji:" + event.emoji.id
    )
    return (
        NewInteraction(
            channel=channel(
                bot,
                Scene(
                    event.channel_id,
                    SceneType.CHANNEL_TEXT,
                    parent=Scene(event.guild_id, SceneType.GUILD),
                ),
            ),
            kind="reaction",
            actor=event.user_id,
            target_external_id=target.id,
            reaction=reaction,
            operation=(
                "add" if isinstance(event, MessageReactionAddEvent) else "remove"
            ),
            source="event",
        ),
    )


async def confirm(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    *,
    catalog: object = None,
) -> tuple[Confirmation, ...] | None:
    """Return QQ send confirmations through the shared boundary."""
    del bot, catalog
    if api not in {"post_messages", "post_c2c_messages", "post_group_messages"}:
        return None
    return outgoing(api, data, result)


def event_session(bot: BaseBot, event: object) -> bool:
    """QQ C2C and group creation events carry their full session."""
    from nonebot.adapters.qq.event import (
        C2CMessageCreateEvent,
        GroupMessageCreateEvent,
    )

    del bot
    return isinstance(event, (C2CMessageCreateEvent, GroupMessageCreateEvent))


async def enrich(bot: BaseBot, message: StoredMessage, profiles: ProfileWriter) -> None:
    """Refresh QQ presentation profiles through the native boundary."""
    from apeiria.messaging.native.profiles import enrich_qq

    await enrich_qq(bot, message, profiles)


def reply_token(observations: Iterable[Observation]) -> str | None:
    """Read QQ's persisted REFIDX token for a reply reference."""
    return quote_reference(observations)
