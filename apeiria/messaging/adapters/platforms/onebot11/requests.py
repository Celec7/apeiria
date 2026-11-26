"""Translate concrete OneBot V11 request flags, decisions and private replies."""

import json

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import (
    ActionFailed,
    Bot,
    FriendRequestEvent,
    GroupRequestEvent,
    MessageEvent,
)

from apeiria.messaging.adapters.request_contracts import (
    Decision,
    Incoming,
    RefusedError,
)


async def incoming(bot: BaseBot, event: Event) -> Incoming | None:
    """Keep the platform flag as identity while retaining event time separately."""
    if isinstance(event, FriendRequestEvent):
        kind, group = "friend", None
    elif isinstance(event, GroupRequestEvent):
        kind = "group_add" if event.sub_type == "add" else "group_invite"
        group = str(event.group_id)
    else:
        return None
    return Incoming(
        platform="onebot.v11",
        bot=bot.self_id,
        kind=kind,
        key=(event.flag,),
        credential={"flag": event.flag},
        user=str(event.user_id),
        group=group,
        comment=event.comment or "",
        occurred_at_ms=int(event.time) * 1000,
    )


async def apply(bot: BaseBot, value: Incoming, decision: Decision) -> None:
    """Call only the native API for this retained request type."""
    assert isinstance(bot, Bot)
    try:
        if value.kind == "friend":
            if decision.action == "reject" and decision.note:
                reason = "OneBot 好友拒绝不支持附加理由，未执行"
                raise RefusedError(reason)
            await bot.set_friend_add_request(
                flag=str(value.credential["flag"]),
                approve=decision.action == "approve",
                **({"remark": decision.note} if decision.action == "approve" else {}),
            )
        else:
            if decision.action == "approve" and decision.note:
                reason = "OneBot 入群同意不支持附加备注，未执行"
                raise RefusedError(reason)
            await bot.set_group_add_request(
                flag=str(value.credential["flag"]),
                approve=decision.action == "approve",
                sub_type="add" if value.kind == "group_add" else "invite",
                **({"reason": decision.note} if decision.action == "reject" else {}),
            )
    except ActionFailed as exc:
        raise RefusedError("平台未接受审批，请检查申请状态及机器人权限") from exc


async def notify(bot: BaseBot, target: str, text: str) -> tuple[str, ...]:
    """Send literal private text and correlate only confirmed native identities."""
    try:
        result = await bot.call_api(
            "send_private_msg", user_id=int(target), message=text, auto_escape=True
        )
    except ActionFailed as exc:
        raise RefusedError("平台未接受申请通知") from exc
    identity = result.get("message_id") if isinstance(result, dict) else None
    return (
        (str(identity),)
        if isinstance(identity, int | str)
        and not isinstance(identity, bool)
        and str(identity).strip()
        else ()
    )


def reply(event: Event) -> str | None:
    """Accept quotes only in native private conversations."""
    return (
        str(event.reply.message_id)
        if isinstance(event, MessageEvent)
        and (event.message_type == "private" and event.reply is not None)
        else None
    )


def source(bot: BaseBot, event: Event) -> str:
    """Scope native command identity to the physical Bot and session."""
    assert isinstance(event, MessageEvent)
    return json.dumps(
        ("onebot.v11", bot.self_id, event.get_session_id(), event.message_id)
    )


request_incoming = incoming
request_apply = apply
request_notify = notify
request_reply = reply
request_source = source
