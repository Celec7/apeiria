"""Construct shared outbound facts from native protocol confirmations."""

from typing import TYPE_CHECKING, Any

from nonebot.log import logger

from apeiria.messaging.native import capture
from apeiria.messaging.native.observation import snapshot
from apeiria.messaging.native.session import channel, self_id
from apeiria.messaging.types import Identity, NewMessage

if TYPE_CHECKING:
    from nonebot.adapters import Bot

    from apeiria.messaging.adapters import Confirmation


def _fact(
    bot: Bot, value: Confirmation, api: str, data: dict[str, Any], result: Any
) -> NewMessage:
    """Build confirmed facts using the same Uninfo scene projection as ingress."""
    physical = self_id(bot)
    platform = getattr(bot, "platform", None)
    key = channel(
        bot, value.scene, platform=platform if isinstance(platform, str) else None
    )
    return capture.outgoing(
        key,
        value.message.extract_plain_text(),
        Identity(id=physical, kind="bot"),
        value.recipient
        or Identity(id=key.target, kind="user" if key.kind == "private" else key.kind),
        external_id=value.external_id,
        sent_at_ms=value.sent_at_ms,
        reply_to=value.reply_to,
        segments=capture.parts(value.message),
        observation=value.observation
        or snapshot("api", {"api": api, "request": data, "result": result}),
    )


async def outgoing(
    bot: Bot,
    api: str,
    data: dict[str, Any],
    result: Any,
    *,
    catalog: Any = None,
) -> tuple[NewMessage, ...]:
    """Observe allowlisted sends through the resolved platform boundary."""
    from apeiria.messaging.adapters.registry import default_registry

    try:
        values = await default_registry.resolve(bot).observation.confirm(
            bot, api, data, result, catalog=catalog
        )
    except LookupError, ValueError:
        return ()
    if values is None:
        return ()
    if not values:
        logger.warning(
            "{} {} {} has no supported confirmation or explicit destination; "
            "no sent message was recorded. "
            "Check the platform result before any resend.",
            bot.type,
            bot.self_id,
            api,
        )
        return ()
    return tuple(
        value if isinstance(value, NewMessage) else _fact(bot, value, api, data, result)
        for value in values
    )
