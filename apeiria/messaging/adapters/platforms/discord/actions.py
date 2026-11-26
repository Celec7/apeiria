"""Platform-specific native actions."""

# ruff: noqa: TID252

from __future__ import annotations

from apeiria.messaging.adapters.base import BasePlatform
from apeiria.messaging.adapters.contracts import OperationContext
from apeiria.platforms.values import (
    MessageAnchor,
    Outcome,
    PlatformKey,
    ReactionSpec,
)

from .. import spec_for
from ..action_support import (
    MarkdownDelta,
    _call,
    _context,
    _integer,
)


class DiscordDelta(MarkdownDelta):
    """Add Discord historical anchor actions on top of Base."""

    async def recall(self, ctx: OperationContext, target: MessageAnchor) -> Outcome:
        """Delete a Discord message by channel and message identity."""
        if self.spec.implementation("recall", ctx.scene.kind, _context(ctx)) != "delta":
            return await super().recall(ctx, target)
        if ctx.scene.kind != "channel":
            return "failed"
        message_id = _integer(target.external_id)
        channel_id = _integer(ctx.scene.id)
        if message_id is None or channel_id is None:
            return "failed"
        return await _call(
            ctx.handles.bot,
            "delete_message",
            channel_id=channel_id,
            message_id=message_id,
        )

    async def react(
        self,
        ctx: OperationContext,
        target: MessageAnchor,
        reaction: ReactionSpec,
    ) -> Outcome:
        """Apply one Discord historical anchor reaction."""
        if self.spec.implementation("react", ctx.scene.kind, _context(ctx)) != "delta":
            return await super().react(ctx, target, reaction)
        if ctx.scene.kind != "channel":
            return "failed"
        message_id = _integer(target.external_id)
        channel_id = _integer(ctx.scene.id)
        if message_id is None or channel_id is None:
            return "failed"
        api = "delete_own_reaction" if reaction.remove else "create_reaction"
        return await _call(
            ctx.handles.bot,
            api,
            channel_id=channel_id,
            message_id=message_id,
            emoji=reaction.value,
        )

    async def feedback(self, ctx: OperationContext, *, success: bool) -> Outcome:
        """React to the current Discord message with the command outcome."""
        from nonebot.adapters.discord.event import MessageCreateEvent

        event = ctx.handles.event
        if not isinstance(event, MessageCreateEvent):
            return "failed"
        return await _call(
            ctx.handles.bot,
            "create_reaction",
            channel_id=event.channel_id,
            message_id=event.id,
            emoji="✅" if success else "❌",
        )


def build(key: PlatformKey) -> BasePlatform:
    """Build the Discord action overlay."""
    return DiscordDelta(spec_for(key), "discord")
