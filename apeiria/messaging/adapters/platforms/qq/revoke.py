"""Verify qq revoke targets at the platform boundary."""

from nonebot.adapters import Bot, Event


async def revoke_target(bot: Bot, event: Event) -> str | None:
    """Use the Adapter's platform lookup and verify author, message and address."""
    from nonebot.adapters.qq import Bot as QQBot
    from nonebot.adapters.qq.event import GuildMessageEvent

    if not (isinstance(bot, QQBot) and isinstance(event, GuildMessageEvent)):
        return None
    reference, value = event.message_reference, event.reply
    if (
        reference is None
        or value is None
        or not reference.message_id
        or value.id != reference.message_id
        or value.author.id != bot.self_info.id
        or value.channel_id != event.channel_id
        or value.guild_id != event.guild_id
    ):
        return None
    return value.id


def revoke_trigger(bot: Bot, event: Event) -> str | None:
    """Read the command message identity."""
    from nonebot.adapters.qq.event import GuildMessageEvent

    del bot
    return event.id if isinstance(event, GuildMessageEvent) else None
