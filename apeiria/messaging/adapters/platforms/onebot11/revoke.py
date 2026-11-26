"""Verify onebot11 revoke targets at the platform boundary."""

from nonebot.adapters import Bot, Event


async def revoke_target(bot: Bot, event: Event) -> int | None:
    """Require platform-proven authorship and the current group destination."""
    from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageEvent

    if not isinstance(event, MessageEvent) or event.reply is None:
        return None
    reply = event.reply
    references = event.original_message["reply"]
    if (
        str(reply.sender.user_id) != bot.self_id
        or not references
        or str(references[0].data.get("id")) != str(reply.message_id)
    ):
        return None
    if not isinstance(event, GroupMessageEvent) or reply.message_type != "group":
        return None
    extra = reply.model_extra or {}
    if str(extra.get("group_id", "")) != str(event.group_id):
        return None
    return reply.message_id


def revoke_trigger(bot: Bot, event: Event) -> int | None:
    """Read the command message identity."""
    from nonebot.adapters.onebot.v11 import MessageEvent

    del bot
    return event.message_id if isinstance(event, MessageEvent) else None
