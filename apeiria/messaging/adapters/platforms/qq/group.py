"""Read and administer QQ groups through official native APIs."""

from datetime import UTC, datetime, timedelta

from apeiria.messaging.adapters.contracts import OperationContext
from apeiria.messaging.adapters.platforms.action_support import _call
from apeiria.messaging.types import GroupBotState, GroupInfo
from apeiria.platforms.values import ActorRef, Outcome


def _milliseconds(value: datetime | None) -> int | None:
    """Convert an optional native timestamp to Unix milliseconds."""
    return int(value.timestamp() * 1000) if value is not None else None


async def info(ctx: OperationContext) -> GroupInfo | None:
    """Read the current QQ group's optional metadata."""
    if ctx.scene.kind != "group":
        return None
    try:
        value = await ctx.handles.bot.get_group_info(group_id=ctx.scene.id)
    except Exception:  # noqa: BLE001 - group metadata is optional.
        return None
    return GroupInfo(
        id=value.group_openid,
        name=value.group_name or None,
        description=value.group_finger_memo or None,
        classification=value.group_class_text or None,
        tags=tuple(value.group_tags),
        member_count=value.group_member_num,
    )


async def bot_state(ctx: OperationContext) -> GroupBotState | None:
    """Read the current Bot's role and message policy in one QQ group."""
    if ctx.scene.kind != "group":
        return None
    try:
        value = await ctx.handles.bot.get_group_bot_state(group_id=ctx.scene.id)
    except Exception:  # noqa: BLE001 - group state is optional evidence.
        return None
    return GroupBotState(
        role=value.member_role,
        allow_proactive=value.allow_proactive_msg,
        receive_setting=value.recv_msg_setting,
        joined_at_ms=_milliseconds(value.joined_at),
    )


async def mute(
    ctx: OperationContext, member: ActorRef, duration_ms: int | None
) -> Outcome:
    """Mute one current QQ group member for an optional duration."""
    if ctx.scene.kind != "group" or (duration_ms is not None and duration_ms < 0):
        return "failed"
    try:
        current = await ctx.handles.bot.get_group_mute_setting(group_id=ctx.scene.id)
    except Exception:  # noqa: BLE001 - no safe mutation without current state.
        return "failed"
    existing = any(value.member_openid == member.id for value in current.members)
    expires = (
        datetime.now(UTC) + timedelta(milliseconds=duration_ms)
        if duration_ms is not None
        else None
    )
    from nonebot.adapters.qq.models import SetMemberMuteState

    state = SetMemberMuteState(
        op="update" if existing else "add",
        member_openid=member.id,
        mute_expire_at=expires,
    )
    return await _call(
        ctx.handles.bot,
        "set_group_members_mute",
        group_id=ctx.scene.id,
        members=[state],
    )


async def unmute(ctx: OperationContext, member: ActorRef) -> Outcome:
    """Remove one current QQ group member's mute."""
    if ctx.scene.kind != "group":
        return "failed"
    from nonebot.adapters.qq.models import SetMemberMuteState

    return await _call(
        ctx.handles.bot,
        "set_group_members_mute",
        group_id=ctx.scene.id,
        members=[SetMemberMuteState(op="del", member_openid=member.id)],
    )


async def blacklist(
    ctx: OperationContext, member: ActorRef, *, remove: bool = False
) -> Outcome:
    """Add or remove one current QQ group member from the blacklist."""
    if ctx.scene.kind != "group":
        return "failed"
    return await _call(
        ctx.handles.bot,
        "post_group_member_blacklist",
        group_openid=ctx.scene.id,
        op="del" if remove else "add",
        member_openids=[member.id],
    )


async def remove_members(
    ctx: OperationContext,
    members: tuple[ActorRef, ...],
    *,
    add_to_blacklist: bool = False,
) -> Outcome:
    """Remove bounded current members from one QQ group."""
    if ctx.scene.kind != "group" or not members:
        return "failed"
    return await _call(
        ctx.handles.bot,
        "batch_remove_group_members",
        group_openid=ctx.scene.id,
        member_openids=[member.id for member in members],
        add_to_member_blacklist=add_to_blacklist,
    )
