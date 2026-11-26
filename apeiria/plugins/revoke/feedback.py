"""Attempt revoke feedback through the shared platform action seam."""

from nonebot.adapters import Bot, Event

from apeiria.messaging.adapters.context import event_context
from apeiria.messaging.adapters.registry import actions_for_bot

__all__ = ["feedback"]


async def feedback(bot: Bot, event: Event, *, success: bool) -> None:
    """Attempt the declared native feedback independently from the primary effect."""
    try:
        ctx = event_context(bot, event)
    except ValueError, NotImplementedError:
        return
    await actions_for_bot(bot).feedback(ctx, success=success)
