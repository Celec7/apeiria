"""Platform-specific native actions."""

# ruff: noqa: TID252

from __future__ import annotations

from apeiria.messaging.adapters.base import BasePlatform
from apeiria.messaging.adapters.contracts import (
    OperationContext,
)
from apeiria.platforms.values import (
    ActorRef,
    Outcome,
    PlatformKey,
)

from .. import spec_for
from ..action_support import (
    _call,
    _integer,
)


class OneBotV11Delta(BasePlatform):
    """Add OneBot V11 poke and feedback on top of Base actions."""

    async def poke(self, ctx: OperationContext, target: ActorRef) -> Outcome:
        """Send one verified group or private poke."""
        if self.spec.implementation("poke", ctx.scene.kind, "target") != "delta":
            return "failed"
        user_id = _integer(target.id)
        if user_id is None:
            return "failed"
        arguments: dict[str, int] = {"user_id": user_id}
        if ctx.scene.kind == "group":
            group_id = _integer(ctx.scene.id)
            if group_id is None:
                return "failed"
            arguments["group_id"] = group_id
        elif ctx.scene.kind != "private":
            return "failed"
        return await _call(ctx.handles.bot, "send_poke", **arguments)

    async def feedback(self, ctx: OperationContext, *, success: bool) -> Outcome:
        """React to the current OneBot message with the command outcome."""
        from nonebot.adapters.onebot.v11 import MessageEvent

        event = ctx.handles.event
        if not isinstance(event, MessageEvent):
            return "failed"
        return await _call(
            ctx.handles.bot,
            "set_msg_emoji_like",
            message_id=event.message_id,
            emoji_id="124" if success else "424",
        )


def build(key: PlatformKey) -> BasePlatform:
    """Build the OneBot V11 action overlay."""
    return OneBotV11Delta(spec_for(key))
