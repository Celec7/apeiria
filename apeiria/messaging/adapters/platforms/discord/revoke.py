"""Verify discord revoke targets at the platform boundary."""

from nonebot.adapters import Bot, Event


async def revoke_target(bot: Bot, event: Event) -> str | None:
    """Check the queried author, message and native channel against the reference."""
    from nonebot.adapters.discord.api import UNSET, MessageReferenceType
    from nonebot.adapters.discord.event import MessageCreateEvent

    if not isinstance(event, MessageCreateEvent):
        return None
    reference, reply = event.message_reference, event.reply
    if (
        reference is UNSET
        or reply is None
        or reference.type not in (UNSET, MessageReferenceType.DEFAULT)
        or reference.message_id != reply.id
        or reference.channel_id != event.channel_id
        or reply.channel_id != event.channel_id
        or str(reply.author.id) != bot.self_id
        or reply.webhook_id is not UNSET
    ):
        return None
    return str(reply.id)


def revoke_trigger(bot: Bot, event: Event) -> str | None:
    """Read the command message identity."""
    from nonebot.adapters.discord.event import MessageCreateEvent

    del bot
    return str(event.id) if isinstance(event, MessageCreateEvent) else None
