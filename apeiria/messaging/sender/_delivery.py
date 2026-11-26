"""Resolve native destinations and link confirmed platform identities."""

from typing import TYPE_CHECKING

import nonebot
from nonebot.log import logger

from apeiria.messaging.ports import MessageReader
from apeiria.messaging.types import Channel, MessageRef, Origin
from apeiria.platforms.identity import adapter_namespace

if TYPE_CHECKING:
    from nonebot.adapters import Bot

    from apeiria.messaging.types import Outbound

__all__ = ["destination", "linked_external"]


def destination(channel: Channel) -> Bot | Outbound:
    """Require the recorded bot and adapter namespace, with no target fallback."""
    from apeiria.messaging.types import Outbound

    bot = nonebot.get_bots().get(channel.bot)
    if bot is None:
        return Outbound(status="failed", code="bot_disconnected")
    namespace = adapter_namespace(bot.type)
    if channel.platform != namespace and not channel.platform.startswith(
        namespace + "."
    ):
        return Outbound(status="failed", code="adapter_mismatch")
    if channel.kind == "guild":
        return Outbound(status="failed", code="unsupported_destination")
    return bot


async def linked_external(
    messages: MessageReader,
    channel: Channel,
    external_id: str,
    source: Origin,
    adapter: str,
) -> Outbound:
    """Link one confirmed platform identity without retrying the send."""
    from apeiria.messaging.types import Outbound

    refs: list[MessageRef] = []
    try:
        saved = (
            await messages.get(int(external_id))
            if adapter == "WebChat" and external_id.isdecimal()
            else await messages.find(channel, direction="out", external_id=external_id)
        )
        if (
            saved is not None
            and saved.channel_id == channel.id
            and saved.direction == "out"
            and saved.origin == source
        ):
            refs.append(saved.ref)
    except Exception:  # noqa: BLE001 - accepted output must never become retryable.
        logger.warning(
            "Native outbound {} was accepted but its history could not be linked",
            source.ref,
        )
    if not refs:
        logger.warning(
            "Native outbound {} was accepted without a durable message reference; "
            "inspect Messaging, do not resend",
            source.ref,
        )
    return Outbound(
        status="sent",
        messages=tuple(refs),
        code=None if refs else "history_unavailable",
    )
