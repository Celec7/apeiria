"""Platform-specific native actions."""

# ruff: noqa: TID252

from __future__ import annotations

from nonebot.exception import ActionFailed

from apeiria.messaging.adapters.base import BasePlatform
from apeiria.messaging.adapters.contracts import (
    OperationContext,
    Receipt,
    ResolvedContent,
    RoleView,
    SendContext,
    SendResult,
)
from apeiria.messaging.types import MemberDirectory, MemberProfile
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
)

MAX_GUILD_MEMBERS = 512
_SATORI_ROLE_LEVELS = {
    "OWNER": 100,
    "owner": 100,
    "ADMINISTRATOR": 10,
    "administrator": 10,
    "ADMIN": 10,
    "admin": 10,
    "CHANNEL_ADMINISTRATOR": 8,
    "channel_administrator": 8,
    "CHANNEL_ADMIN": 8,
    "channel_admin": 8,
    "MEMBER": 1,
    "member": 1,
}


def _guild_id(ctx: OperationContext) -> str | None:
    """Read the guild containing a Satori channel or guild scene."""
    if ctx.scene.kind == "guild":
        return ctx.scene.id
    if ctx.scene.kind == "channel":
        return ctx.scene.parent or ctx.scene.id
    return None


def _role(member: object) -> tuple[int, str] | None:
    """Select the highest known Satori role without inventing authority."""
    roles = getattr(member, "roles", ())
    values = []
    for role in roles:
        identity = getattr(role, "id", None)
        name = getattr(role, "name", None) or identity
        if not isinstance(identity, str) or not isinstance(name, str):
            continue
        level = _SATORI_ROLE_LEVELS.get(identity, _SATORI_ROLE_LEVELS.get(name))
        if level is not None:
            values.append((level, name))
    return max(values, default=None)


def _profile(member: object) -> MemberProfile | None:
    """Project one Satori guild member without retaining its native model."""
    user = getattr(member, "user", None)
    if user is None:
        return None
    joined = getattr(member, "joined_at", None)
    role = _role(member)
    return MemberProfile(
        id=user.id,
        name=user.name,
        card=getattr(member, "nick", None),
        platform_role=role[1] if role is not None else None,
        is_bot=user.is_bot,
        joined_at_ms=int(joined.timestamp() * 1000) if joined is not None else None,
    )


class SatoriDelta(BasePlatform):
    """Add Satori native sends and historical anchor actions on top of Base."""

    async def send(self, ctx: SendContext, content: ResolvedContent) -> SendResult:
        """Send through Satori's native message_create API once."""
        if content.markdown is not None:
            return SendResult(outcome="failed", code="unsupported_content")
        from nonebot_plugin_alconna.uniseg import UniMessage
        from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed

        from apeiria.messaging.origin import origin

        try:
            exported = await UniMessage(self._parts(ctx, content)).export(
                ctx.handles.bot, fallback=False
            )
        except SerializeFailed, NotImplementedError:
            return SendResult(outcome="failed", code="unsupported_content")
        try:
            with origin(ctx.origin):
                values = await ctx.handles.bot.call_api(
                    "message_create",
                    channel_id=ctx.scene.id,
                    content=str(exported),
                )
        except ActionFailed:
            return SendResult(outcome="failed", code="platform_rejected")
        except Exception:  # noqa: BLE001 - transport outcome is not inferable.
            return SendResult(outcome="unknown", code="transport_error")
        identity = getattr(values[0], "id", None) if values else None
        if not identity:
            return SendResult(outcome="unknown", code="message_id_unavailable")
        return SendResult(
            outcome="done",
            receipt=Receipt(
                external_id=str(identity),
                reply_to=ctx.reply.external_id if ctx.reply is not None else None,
                native_handle=values,
            ),
        )

    async def recall(self, ctx: OperationContext, target: MessageAnchor) -> Outcome:
        """Delete one Satori message from a persisted channel and message ID."""
        if self.spec.implementation("recall", ctx.scene.kind, _context(ctx)) != "delta":
            return await super().recall(ctx, target)
        return await _call(
            ctx.handles.bot,
            "message_delete",
            channel_id=ctx.scene.id,
            message_id=target.external_id,
        )

    async def react(
        self,
        ctx: OperationContext,
        target: MessageAnchor,
        reaction: ReactionSpec,
    ) -> Outcome:
        """Apply one Satori reaction to a persisted message anchor."""
        if self.spec.implementation("react", ctx.scene.kind, _context(ctx)) != "delta":
            return await super().react(ctx, target, reaction)
        return await _call(
            ctx.handles.bot,
            "reaction_delete" if reaction.remove else "reaction_create",
            channel_id=ctx.scene.id,
            message_id=target.external_id,
            emoji_id=reaction.value,
        )

    async def query_member(
        self, ctx: OperationContext, user: ActorRef
    ) -> MemberProfile | None:
        """Read one Satori guild member through the native role-bearing API."""
        guild_id = _guild_id(ctx)
        if guild_id is None:
            return await super().query_member(ctx, user)
        try:
            member = await ctx.handles.bot.guild_member_get(
                guild_id=guild_id, user_id=user.id
            )
        except Exception:  # noqa: BLE001 - unavailable membership evidence fails closed.
            return None
        return _profile(member)

    async def query_members(self, ctx: OperationContext) -> MemberDirectory:
        """Enumerate Satori guild members with role fields and bounded evidence."""
        guild_id = _guild_id(ctx)
        if guild_id is None:
            return await super().query_members(ctx)
        values: list[MemberProfile] = []
        next_token: str | None = None
        try:
            while len(values) < MAX_GUILD_MEMBERS:
                page = await ctx.handles.bot.guild_member_list(
                    guild_id=guild_id, next_token=next_token
                )
                for member in page.data:
                    profile = _profile(member)
                    if profile is not None:
                        values.append(profile)
                    if len(values) >= MAX_GUILD_MEMBERS:
                        return MemberDirectory(
                            available=True,
                            members=tuple(values),
                            complete=False,
                        )
                next_token = page.next
                if next_token is None:
                    return MemberDirectory(
                        available=bool(values),
                        members=tuple(values),
                        complete=True,
                    )
        except Exception:  # noqa: BLE001 - partial evidence remains honest.
            return MemberDirectory(
                available=bool(values),
                members=tuple(values),
                complete=False,
            )
        return MemberDirectory(
            available=bool(values),
            members=tuple(values),
            complete=False,
        )

    async def query_role(
        self, ctx: OperationContext, user: ActorRef
    ) -> RoleView | None:
        """Read one Satori guild member's native role authority."""
        guild_id = _guild_id(ctx)
        if guild_id is None:
            return await super().query_role(ctx, user)
        try:
            member = await ctx.handles.bot.guild_member_get(
                guild_id=guild_id, user_id=user.id
            )
        except Exception:  # noqa: BLE001 - unavailable role evidence fails closed.
            return None
        role = _role(member)
        if role is None:
            return None
        return RoleView(level=role[0], name=role[1])

    async def feedback(self, ctx: OperationContext, *, success: bool) -> Outcome:
        """React to the current Satori message with the command outcome."""
        from nonebot.adapters.satori.event import MessageCreatedEvent

        event = ctx.handles.event
        if not isinstance(event, MessageCreatedEvent):
            return "failed"
        return await _call(
            ctx.handles.bot,
            "reaction_create",
            channel_id=event.channel.id,
            message_id=event.message.id,
            emoji_id="✅" if success else "❌",
        )


def build(key: PlatformKey) -> BasePlatform:
    """Build the Satori action overlay."""
    return SatoriDelta(spec_for(key))
