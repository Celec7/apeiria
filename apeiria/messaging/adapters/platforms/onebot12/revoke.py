"""Verify onebot12 revoke targets at the platform boundary."""

from nonebot.adapters import Bot, Event


async def revoke_target(bot: Bot, event: Event) -> str | None:
    """Trust the Adapter's original native quote without inventing a query."""
    from nonebot.adapters.onebot.v12 import Bot as V12Bot
    from nonebot.adapters.onebot.v12.event import (
        ChannelMessageEvent,
        GroupMessageEvent,
        MessageEvent,
    )

    if not (
        isinstance(bot, V12Bot)
        and isinstance(event, MessageEvent)
        and event.self.user_id == bot.self_id
        and event.self.platform == bot.platform
        and bool(event.user_id)
        and event.user_id != bot.self_id
        and event.reply is not None
    ):
        return None
    reply = event.reply
    references = event.original_message["reply"]
    if (
        len(references) != 1
        or not reply.message_id.strip()
        or reply.message_id == event.message_id
        or reply.user_id != bot.self_id
        or references[0].data.get("message_id") != reply.message_id
        or references[0].data.get("user_id") != reply.user_id
    ):
        return None
    if isinstance(event, GroupMessageEvent) and not event.group_id:
        return None
    if isinstance(event, ChannelMessageEvent) and not (
        event.guild_id and event.channel_id
    ):
        return None
    return reply.message_id


def revoke_trigger(bot: Bot, event: Event) -> str | None:
    """Read the command message identity."""
    from nonebot.adapters.onebot.v12.event import MessageEvent

    del bot
    return event.message_id if isinstance(event, MessageEvent) else None
