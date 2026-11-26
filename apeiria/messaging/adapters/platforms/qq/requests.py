"""Translate QQ group join requests and private notices through native APIs."""

import json

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event
from nonebot.adapters.qq import Bot
from nonebot.adapters.qq.event import (
    C2CMessageCreateEvent,
    GroupJoinRequestEvent,
    GroupMessageCreateEvent,
)
from nonebot.adapters.qq.exception import ActionFailed

from apeiria.messaging.adapters.request_contracts import (
    Decision,
    Incoming,
    RefusedError,
)


async def incoming(bot: BaseBot, event: Event) -> Incoming | None:
    """Read one actionable QQ group join request."""
    if not isinstance(event, GroupJoinRequestEvent):
        return None
    if not event.join_request_id or not event.member_openid:
        return None
    verify = event.verify_info
    return Incoming(
        platform="qq",
        bot=bot.self_id,
        kind="group_invited_join" if event.apply_source == "invited" else "group_add",
        key=(event.join_request_id,),
        credential={
            "join_request_id": event.join_request_id,
            "group_openid": event.group_openid,
            "member_openid": event.member_openid,
        },
        user=event.member_openid,
        group=event.group_openid,
        invited=event.invited_by,
        comment=(verify.verify_message or "") if verify is not None else "",
        occurred_at_ms=int(event.apply_at.timestamp() * 1000),
        user_name=event.username,
    )


async def apply(bot: BaseBot, value: Incoming, decision: Decision) -> None:
    """Apply one QQ group join decision within its retained native identity."""
    assert isinstance(bot, Bot)
    if value.group is None or value.user is None:
        reason = "QQ 申请缺少群或成员标识，未执行审批"
        raise RefusedError(reason)
    approve = decision.action == "approve"
    try:
        await bot.approval_join_request(
            group_id=value.group,
            member_openid=value.user,
            op="approve" if approve else "decline",
            join_request_id=str(value.credential["join_request_id"]),
            reject_reason=(decision.note or None) if not approve else None,
        )
    except ActionFailed as exc:
        raise RefusedError("平台未接受入群申请审批") from exc


async def notify(bot: BaseBot, target: str, text: str) -> tuple[str, ...]:
    """Send one literal private notice to a QQ OpenID administrator."""
    assert isinstance(bot, Bot)
    try:
        result = await bot.send_to_c2c(target, text)
    except ActionFailed as exc:
        raise RefusedError("平台未接受申请通知") from exc
    identity = getattr(result, "id", None)
    return (str(identity),) if identity else ()


def reply(event: Event) -> str | None:
    """QQ group/C2C quotes cannot identify a durable notice message."""
    del event
    return None


def source(bot: BaseBot, event: Event) -> str:
    """Bind one QQ command to its physical Bot and native message."""
    if not isinstance(event, (C2CMessageCreateEvent, GroupMessageCreateEvent)):
        raise TypeError
    return json.dumps(("qq", bot.self_id, event.get_session_id(), event.id))


request_incoming = incoming
request_apply = apply
request_notify = notify
request_reply = reply
request_source = source
