"""Preserve Milky request rounds and distinct group approval credentials."""

import json

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event
from nonebot.adapters.milky import Bot
from nonebot.adapters.milky.event import (
    FriendRequestEvent,
    GroupInvitationEvent,
    GroupInvitedJoinRequestEvent,
    GroupJoinRequestEvent,
    MessageEvent,
)
from nonebot.adapters.milky.exception import ActionFailed

from apeiria.messaging.adapters.request_contracts import (
    Decision,
    ExpiredError,
    Incoming,
    RefusedError,
    ResolvedError,
)


async def _friends(bot: Bot, uid: str) -> list:
    """Read both native lists because request events omit the filtering flag."""
    records = []
    for filtered in (False, True):
        records.extend(
            value
            for value in await bot.get_friend_requests(limit=100, is_filtered=filtered)
            if value.initiator_uid == uid
        )
    return records


async def incoming(bot: BaseBot, event: Event) -> Incoming | None:
    """Use native request timestamps or sequence numbers, never the receive clock."""
    assert isinstance(bot, Bot)
    if isinstance(event, FriendRequestEvent):
        return Incoming(
            platform="milky",
            bot=bot.self_id,
            kind="friend",
            key=(event.data.initiator_uid, str(event.time)),
            credential={"uid": event.data.initiator_uid, "time": event.time},
            user=str(event.data.initiator_id),
            comment=event.data.comment,
            occurred_at_ms=event.time * 1000,
        )
    if not isinstance(
        event,
        GroupJoinRequestEvent | GroupInvitedJoinRequestEvent | GroupInvitationEvent,
    ):
        return None
    invitation = isinstance(event, GroupInvitationEvent)
    credential: dict[str, str | int | bool] = {"group_id": event.data.group_id}
    if invitation:
        credential["invitation_seq"] = event.data.invitation_seq
    else:
        credential["notification_seq"] = event.data.notification_seq
        credential["is_filtered"] = getattr(event.data, "is_filtered", False)
        credential["notification_type"] = (
            "join_request"
            if isinstance(event, GroupJoinRequestEvent)
            else "invited_join_request"
        )
    return Incoming(
        platform="milky",
        bot=bot.self_id,
        kind="group_invite"
        if invitation
        else (
            "group_add"
            if isinstance(event, GroupJoinRequestEvent)
            else "group_invited_join"
        ),
        key=(
            str(event.data.group_id),
            str(
                event.data.invitation_seq if invitation else event.data.notification_seq
            ),
        ),
        credential=credential,
        user=str(event.data.initiator_id),
        group=str(event.data.group_id),
        invited=str(event.data.target_user_id)
        if isinstance(event, GroupInvitedJoinRequestEvent)
        else None,
        comment=getattr(event.data, "comment", ""),
        occurred_at_ms=event.time * 1000,
    )


async def verify(bot: Bot, value: Incoming) -> bool:
    """Refuse replacement rounds before invoking the UID-addressed approval API."""
    uid = str(value.credential["uid"])
    try:
        records = [
            item
            for item in await _friends(bot, uid)
            if str(item.target_user_id) == bot.self_id
        ]
    except Exception as exc:
        raise RefusedError("无法核实申请状态，未执行审批") from exc
    matches = [
        item
        for item in records
        if item.time == value.credential["time"]
        and str(item.target_user_id) == bot.self_id
        and str(item.initiator_id) == value.user
    ]
    if len(matches) != 1:
        raise RefusedError("无法核实原好友申请，请在平台查看；未执行审批")
    current = matches[0]
    if any(item.time > current.time for item in records):
        raise ExpiredError("该申请已被同一用户的新申请替代")
    if current.state in {"accepted", "rejected"}:
        raise ResolvedError("approved" if current.state == "accepted" else "rejected")
    if current.state != "pending":
        raise ExpiredError("该申请在平台上已不再待处理")
    return current.is_filtered


async def apply(bot: BaseBot, value: Incoming, decision: Decision) -> None:
    """Use each actual Milky endpoint without translating it into OneBot flags."""
    assert isinstance(bot, Bot)
    approve = decision.action == "approve"
    try:
        if value.kind == "friend":
            if approve and decision.note:
                reason = "Milky 好友同意不支持附加备注，未执行"
                raise RefusedError(reason)
            filtered = await verify(bot, value)
            api = "accept_friend_request" if approve else "reject_friend_request"
            await bot.call_api(
                api,
                initiator_uid=value.credential["uid"],
                is_filtered=filtered,
                **({"reason": decision.note} if not approve and decision.note else {}),
            )
        elif value.kind == "group_invite":
            if decision.note:
                reason = "Milky 机器人入群邀请不支持附加理由或备注，未执行"
                raise RefusedError(reason)
            await bot.call_api(
                "accept_group_invitation" if approve else "reject_group_invitation",
                **value.credential,
            )
        else:
            if approve and decision.note:
                reason = "Milky 入群同意不支持附加备注，未执行"
                raise RefusedError(reason)
            await bot.call_api(
                "accept_group_request" if approve else "reject_group_request",
                **value.credential,
                **({"reason": decision.note} if not approve and decision.note else {}),
            )
    except ActionFailed as exc:
        raise RefusedError("平台未接受审批，请检查申请状态及机器人权限") from exc


async def notify(bot: BaseBot, target: str, text: str) -> tuple[str, ...]:
    """Retain the confirmed sequence of a literal native friend message."""
    assert isinstance(bot, Bot)
    try:
        result = await bot.send_private_message(user_id=int(target), message=text)
    except ActionFailed as exc:
        raise RefusedError("平台未接受申请通知") from exc
    return (str(result.message_seq),)


def reply(event: Event) -> str | None:
    """Read resolved friend-message replies in their original native scene."""
    if (
        isinstance(event, MessageEvent)
        and event.data.message_scene == "friend"
        and event.reply
    ):
        return str(event.reply.message_seq)
    return None


def source(bot: BaseBot, event: Event) -> str:
    """Bind a Milky command sequence to its peer and native Bot."""
    assert isinstance(event, MessageEvent)
    return json.dumps(
        (
            "milky",
            bot.self_id,
            event.data.message_scene,
            event.data.peer_id,
            event.data.message_seq,
        )
    )


request_incoming = incoming
request_verify = verify
request_apply = apply
request_notify = notify
request_reply = reply
request_source = source
