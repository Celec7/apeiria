"""Verify milky revoke targets at the platform boundary."""

from nonebot.adapters import Bot, Event


async def revoke_target(bot: Bot, event: Event) -> int | None:
    """Check the SDK's platform lookup against its original sequence and scene."""
    from nonebot.adapters.milky.event import MessageEvent

    if not isinstance(event, MessageEvent):
        return None
    reply = event.reply
    references = event.original_message["reply"]
    if (
        reply is None
        or not references
        or references[0].data.get("message_seq") != reply.message_seq
        or str(reply.sender_id) != bot.self_id
        or reply.message_scene != event.data.message_scene
        or reply.peer_id != event.data.peer_id
    ):
        return None
    return reply.message_seq


def revoke_trigger(bot: Bot, event: Event) -> int | None:
    """Read the command message identity."""
    from nonebot.adapters.milky.event import MessageEvent

    del bot
    return event.data.message_seq if isinstance(event, MessageEvent) else None
