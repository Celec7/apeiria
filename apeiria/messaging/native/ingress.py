"""Capture native messages using Uninfo identity and scene semantics."""

from nonebot.adapters import Bot, Event
from nonebot.adapters import Message as NativeMessage
from nonebot.log import logger

from apeiria.messaging.native import capture
from apeiria.messaging.native.observation import snapshot
from apeiria.messaging.native.session import channel, extract, self_id
from apeiria.messaging.types import Identity, NewMessage


def _details(bot: Bot, event: Event) -> capture.Details | None:
    """Load only the protocol supplement selected by the canonical platform."""
    from apeiria.messaging.adapters.registry import default_registry

    supplement: capture.Details | None = capture.Details()
    try:
        supplement = default_registry.resolve(bot).observation.details(bot, event)
    except LookupError, ValueError:
        return capture.Details()
    return supplement


def _message_id(bot: Bot, event: Event) -> str | None:
    """Read a native message identity through the resolved observation facet."""
    from apeiria.messaging.adapters.registry import (
        default_registry,
        message_id_fallback,
    )

    try:
        return default_registry.resolve(bot).observation.message_id(bot, event)
    except LookupError, ValueError:
        return message_id_fallback(bot, event)


async def incoming(bot: Bot, event: Event) -> NewMessage | None:
    """Capture SDK messages through one fact builder with small protocol supplements."""
    if event.get_type() != "message":
        return None
    details = _details(bot, event)
    if details is None:
        return None
    from nonebot_plugin_alconna.uniseg import Reply, UniMessage
    from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed

    external_id = _message_id(bot, event)
    # Follow OriginalUniMsg's original-message contract, without attach_reply RPCs.
    message = getattr(event, "original_message", event.get_message())
    if not isinstance(message, NativeMessage):
        reason = "Original event content is not a native message"
        raise TypeError(reason)
    try:
        # Builders may normalize in place; never lend them the event's content.
        replies = UniMessage.of(message.copy(), bot=bot)[Reply]
    except SerializeFailed, NotImplementedError:
        replies = []
        logger.debug("Messaging has no portable reply projection for {}", bot.type)
    info = await extract(bot, event, details)
    if info is None:
        return None
    key = channel(bot, info.scene, platform=info.platform)
    sender = info.user.id
    own = sender == self_id(bot)
    recipient = details.recipient or (
        Identity(id=self_id(bot), kind="bot")
        if key.kind == "private" and not own
        else Identity(id=key.target, kind=key.kind if key.kind != "private" else "user")
    )
    name = details.sender_name if details.sender_name is not None else info.user.name
    return capture.incoming(
        key,
        message,
        Identity(id=sender, kind="user", name=name),
        recipient,
        self_id=self_id(bot),
        external_id=external_id,
        sender_nickname=details.sender_nickname or info.user.name,
        sender_avatar=details.sender_avatar or info.user.avatar,
        platform_role=details.platform_role,
        sender_title=details.sender_title,
        sender_bot_confirmed=details.sender_bot_confirmed,
        sent_at_ms=details.sent_at_ms,
        reply_to=details.reply_to or (str(replies[0].id) if replies else None),
        segments=details.segments,
        observation=details.observation
        or snapshot(
            "event",
            {**event.model_dump(mode="python", exclude_unset=True), "message": message},
        ),
    )
