"""Delete verified messages through the shared action seam."""

from nonebot.adapters import Bot, Event

from apeiria.messaging.adapters.context import event_context
from apeiria.messaging.adapters.contracts import NativeHandles, OperationContext
from apeiria.messaging.adapters.registry import actions_for_bot
from apeiria.platforms.values import MessageAnchor, Outcome

__all__ = ["remove_message"]


async def remove_message(bot: Bot, event: Event, identity: int | str) -> Outcome:
    """Delete one verified message through the shared action seam."""
    try:
        ctx = event_context(bot, event)
    except ValueError, NotImplementedError:
        return "failed"
    actions = actions_for_bot(bot)
    if not actions.spec.supports("recall", ctx.scene.kind, "event"):
        ctx = OperationContext(
            platform=ctx.platform,
            bot_id=bot.self_id,
            scene=ctx.scene,
            handles=NativeHandles(bot=bot),
        )
    return await actions.recall(ctx, MessageAnchor(str(identity), ctx.scene))
