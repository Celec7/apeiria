"""Verify satori revoke targets at the platform boundary."""

import asyncio

from nonebot.adapters import Bot, Event
from nonebot.log import logger

API_TIMEOUT = 30


async def revoke_target(bot: Bot, event: Event) -> str | None:
    """Require fresh platform authorship and scope, ignoring quoted authors."""
    from nonebot.adapters.satori import Bot as SatoriBot
    from nonebot.adapters.satori.event import MessageCreatedEvent

    if not (isinstance(bot, SatoriBot) and isinstance(event, MessageCreatedEvent)):
        return None
    references = event.original_message["quote"]
    identity = event.reply.data.get("id") if event.reply else None
    if (
        not isinstance(identity, str)
        or not identity
        or not references
        or references[0].data.get("id") != identity
    ):
        return None
    try:
        async with asyncio.timeout(API_TIMEOUT):
            value = await bot.message_get(
                channel_id=event.channel.id, message_id=identity
            )
    except Exception:  # noqa: BLE001 - no deletion is safe without verified authorship.
        logger.exception("Satori reference lookup unconfirmed; no deletion attempted")
        return None
    if (
        value.id != identity
        or value.user is None
        or value.user.id != bot.get_self_id()
        or value.channel is None
    ):
        return None
    if (
        value.channel.id != event.channel.id
        or value.channel.type != event.channel.type
        or (value.guild.id if value.guild else value.channel.parent_id or "")
        != (event.guild.id if event.guild else event.channel.parent_id or "")
    ):
        return None
    return identity


def revoke_trigger(bot: Bot, event: Event) -> str | None:
    """Read the command message identity."""
    from nonebot.adapters.satori.event import MessageCreatedEvent

    del bot
    return event.message.id if isinstance(event, MessageCreatedEvent) else None
