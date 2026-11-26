"""Platform-specific native actions."""

# ruff: noqa: TID252

from __future__ import annotations

from datetime import datetime
from typing import Any

from apeiria.messaging.adapters.base import BasePlatform
from apeiria.messaging.adapters.contracts import (
    OperationContext,
    ResolvedAttachment,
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
    _markdown_parts,
    _passive_event,
)

QQ_EMOJI_TYPE_THRESHOLD = 5000
MAX_GROUP_MEMBERS = 512
_QQ_ROLE_LEVELS = {"member": 1, "admin": 2, "owner": 3}


def _milliseconds(value: datetime | None) -> int | None:
    """Convert an optional native timestamp to Unix milliseconds."""
    return int(value.timestamp() * 1000) if value is not None else None


def _profile(member: Any) -> MemberProfile:
    """Project one QQ group member without retaining its native model."""
    joined = getattr(member, "joined_at", None)
    return MemberProfile(
        id=member.member_openid,
        name=member.username,
        platform_role=member.member_role,
        is_bot=getattr(member, "bot", None),
        joined_at_ms=_milliseconds(joined if isinstance(joined, datetime) else None),
        union_openid=getattr(member, "union_openid", None),
    )


def _attachment_parts(values: tuple[ResolvedAttachment, ...]) -> list[Any]:
    """Build QQ local-media segments from bounded attachment content."""
    from nonebot.adapters.qq import MessageSegment
    from nonebot_plugin_alconna.uniseg import Other

    parts: list[Any] = []
    for value in values:
        kind = value.media_type.split("/", maxsplit=1)[0]
        if kind == "image":
            segment = MessageSegment.file_image(value.data, value.name)
        elif kind == "video":
            segment = MessageSegment.file_video(value.data, value.name)
        elif kind in {"audio", "voice"}:
            segment = MessageSegment.file_audio(value.data, value.name)
        else:
            segment = MessageSegment.file_file(value.data, value.name)
        parts.append(Other(segment))
    return parts


class QQDelta(BasePlatform):
    """Add QQ passive replies and historical message actions."""

    async def send(  # noqa: PLR0911 - distinct content and delivery paths.
        self, ctx: SendContext, content: ResolvedContent
    ) -> SendResult:
        """Send QQ Markdown, attachments or passive replies through the event."""
        if error := self._content_error(ctx, content):
            return error
        if content.attachments:
            if ctx.scene.kind == "channel" and any(
                value.media_type.partition("/")[0] != "image"
                for value in content.attachments
            ):
                return SendResult(outcome="failed", code="unsupported_content")
            parts = self._parts(ctx, content)
            parts.extend(_attachment_parts(content.attachments))
            if _passive_event(ctx):
                return await self._send_event(ctx, parts)
            return await self._send_parts(ctx, parts)
        markdown = self.spec.content_spec("markdown")
        if content.markdown is not None:
            if (
                markdown is None
                or markdown.implementation(ctx.scene.kind, "target") != "delta"
            ):
                return SendResult(outcome="failed", code="unsupported_content")
            parts = _markdown_parts(ctx, "qq", content.markdown)
        else:
            parts = self._parts(ctx, content)
        if _passive_event(ctx):
            return await self._send_event(ctx, parts)
        if content.markdown is not None:
            return await self._send_parts(ctx, parts)
        return await super().send(ctx, content)

    async def query_member(
        self, ctx: OperationContext, user: ActorRef
    ) -> MemberProfile | None:
        """Read one QQ group member through the native OpenID API."""
        if ctx.scene.kind != "group":
            return await super().query_member(ctx, user)
        try:
            member = await ctx.handles.bot.call_api(
                "get_group_member",
                group_openid=ctx.scene.id,
                member_openid=user.id,
            )
        except Exception:  # noqa: BLE001 - unavailable membership evidence fails closed.
            return None
        return _profile(member)

    async def query_members(self, ctx: OperationContext) -> MemberDirectory:
        """Enumerate QQ group members across bounded API pages."""
        if ctx.scene.kind != "group":
            return await super().query_members(ctx)
        values: list[MemberProfile] = []
        cursor: str | None = None
        try:
            while len(values) < MAX_GROUP_MEMBERS:
                result = await ctx.handles.bot.call_api(
                    "get_group_members",
                    group_openid=ctx.scene.id,
                    cursor=cursor,
                )
                values.extend(_profile(member) for member in result.members)
                cursor = result.next_cursor
                if len(values) >= MAX_GROUP_MEMBERS:
                    return MemberDirectory(
                        available=True,
                        members=tuple(values[:MAX_GROUP_MEMBERS]),
                        complete=False,
                    )
                if not cursor:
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
        """Read one QQ group member role through the native OpenID API."""
        if ctx.scene.kind != "group":
            return await super().query_role(ctx, user)
        try:
            member = await ctx.handles.bot.call_api(
                "get_group_member",
                group_openid=ctx.scene.id,
                member_openid=user.id,
            )
        except Exception:  # noqa: BLE001 - unavailable role evidence fails closed.
            return None
        role = member.member_role
        if role is None:
            return None
        level = _QQ_ROLE_LEVELS.get(role)
        return RoleView(level=level, name=role) if level is not None else None

    async def recall(self, ctx: OperationContext, target: MessageAnchor) -> Outcome:
        """Delete a QQ message from a persisted anchor, or delegate Base contexts."""
        if self.spec.implementation("recall", ctx.scene.kind, _context(ctx)) != "delta":
            return await super().recall(ctx, target)
        api = {
            "group": "delete_group_message",
            "private": "delete_c2c_message",
            "channel": "delete_message",
        }.get(ctx.scene.kind)
        if api is None:
            return "failed"
        argument = (
            "group_openid"
            if ctx.scene.kind == "group"
            else ("openid" if ctx.scene.kind == "private" else "channel_id")
        )
        return await _call(
            ctx.handles.bot,
            api,
            **{argument: ctx.scene.id, "message_id": target.external_id},
        )

    async def react(
        self,
        ctx: OperationContext,
        target: MessageAnchor,
        reaction: ReactionSpec,
    ) -> Outcome:
        """Apply one QQ channel reaction from a persisted anchor."""
        if self.spec.implementation("react", ctx.scene.kind, _context(ctx)) != "delta":
            return await super().react(ctx, target, reaction)
        if ctx.scene.kind != "channel" or not reaction.value.isdecimal():
            return "failed"
        emoji_type = 1 if int(reaction.value) < QQ_EMOJI_TYPE_THRESHOLD else 2
        api = (
            "delete_own_message_reaction" if reaction.remove else "put_message_reaction"
        )
        return await _call(
            ctx.handles.bot,
            api,
            channel_id=ctx.scene.id,
            message_id=target.external_id,
            type=emoji_type,
            id=reaction.value,
        )


def build(key: PlatformKey) -> BasePlatform:
    """Build the QQ action overlay."""
    return QQDelta(spec_for(key))
