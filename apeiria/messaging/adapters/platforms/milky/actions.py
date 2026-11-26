"""Platform-specific native actions."""

# ruff: noqa: TID252

from __future__ import annotations

from apeiria.messaging.adapters.base import BasePlatform
from apeiria.messaging.adapters.contracts import (
    OperationContext,
)
from apeiria.platforms.values import (
    ActorRef,
    MessageAnchor,
    Outcome,
    PlatformKey,
    ReactionSpec,
)

from .. import spec_for
from ..action_support import (
    _call,
    _context,
    _integer,
    _milky_sequence,
)


class MilkyDelta(BasePlatform):
    """Add Milky nudge on top of Base actions."""

    async def poke(self, ctx: OperationContext, target: ActorRef) -> Outcome:
        """Send one verified group or private nudge."""
        if self.spec.implementation("poke", ctx.scene.kind, "target") != "delta":
            return "failed"
        user_id = _integer(target.id)
        if user_id is None:
            return "failed"
        if ctx.scene.kind == "group":
            group_id = _integer(ctx.scene.id)
            if group_id is None:
                return "failed"
            return await _call(
                ctx.handles.bot,
                "send_group_nudge",
                group_id=group_id,
                user_id=user_id,
            )
        if ctx.scene.kind == "private":
            return await _call(
                ctx.handles.bot,
                "send_friend_nudge",
                user_id=user_id,
            )
        return "failed"

    async def feedback(self, ctx: OperationContext, *, success: bool) -> Outcome:
        """React to the current Milky group message with the command outcome."""
        from nonebot.adapters.milky.event import MessageEvent

        event = ctx.handles.event
        if not isinstance(event, MessageEvent) or event.data.message_scene != "group":
            return "failed"
        return await _call(
            ctx.handles.bot,
            "send_group_message_reaction",
            group_id=event.data.peer_id,
            message_seq=event.data.message_seq,
            reaction="124" if success else "424",
            is_add=True,
        )

    async def react(
        self,
        ctx: OperationContext,
        target: MessageAnchor,
        reaction: ReactionSpec,
    ) -> Outcome:
        """Apply one native Milky group face reaction from a sequence anchor."""
        if self.spec.implementation("react", ctx.scene.kind, _context(ctx)) != "delta":
            return await super().react(ctx, target, reaction)
        if ctx.scene.kind != "group":
            return "failed"
        group_id = _integer(ctx.scene.id)
        sequence = target.sequence or _milky_sequence(target.external_id)
        if group_id is None or sequence is None:
            return "failed"
        return await _call(
            ctx.handles.bot,
            "send_group_message_reaction",
            group_id=group_id,
            message_seq=sequence,
            reaction=reaction.value,
            reaction_type="face",
            is_add=not reaction.remove,
        )


def build(key: PlatformKey) -> BasePlatform:
    """Build the Milky action overlay."""
    return MilkyDelta(spec_for(key))
