"""Translate Satori native notice requests and direct-channel reply identities."""

import json
from http import HTTPStatus

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event
from nonebot.adapters.satori import Bot, Message, MessageSegment
from nonebot.adapters.satori.event import (
    FriendRequestEvent,
    GuildMemberRequestEvent,
    GuildRequestEvent,
    MessageCreatedEvent,
)
from nonebot.adapters.satori.exception import ActionFailed, ApiNotAvailable
from nonebot.adapters.satori.models import ChannelType

from apeiria.messaging.adapters.request_contracts import (
    Decision,
    Incoming,
    RefusedError,
    RequestError,
)


async def incoming(bot: BaseBot, event: Event) -> Incoming | None:
    """Require an actionable request message identity without fabricating flags."""
    assert isinstance(bot, Bot)
    if not isinstance(
        event, FriendRequestEvent | GuildMemberRequestEvent | GuildRequestEvent
    ):
        return None
    if event.message is None or not event.message.id:
        raise RequestError("申请缺少平台请求标识，无法处理")
    return Incoming(
        platform="satori." + bot.platform,
        bot=bot.self_id,
        kind="friend"
        if isinstance(event, FriendRequestEvent)
        else (
            "group_add"
            if isinstance(event, GuildMemberRequestEvent)
            else "group_invite"
        ),
        key=(event.message.id,),
        credential={"request_id": event.message.id},
        user=event.user.id if event.user else None,
        user_name=(event.user.nick or event.user.name) if event.user else None,
        group=event.guild.id if event.guild else None,
        group_name=event.guild.name if event.guild else None,
        comment=event.message.content or "",
        occurred_at_ms=int(event.timestamp.timestamp() * 1000),
    )


async def apply(bot: BaseBot, value: Incoming, decision: Decision) -> None:
    """Distinguish native API refusal from uncertain transport or server errors."""
    api = {
        "friend": "friend_approve",
        "group_add": "guild_member_approve",
        "group_invite": "guild_approve",
    }[value.kind]
    try:
        await bot.call_api(
            api,
            request_id=value.credential["request_id"],
            approve=decision.action == "approve",
            comment=decision.note,
        )
    except ApiNotAvailable as exc:
        raise RefusedError("当前平台未提供该审批接口") from exc
    except ActionFailed as exc:
        if HTTPStatus.BAD_REQUEST <= exc.status_code < HTTPStatus.INTERNAL_SERVER_ERROR:
            raise RefusedError("平台未接受审批，请检查申请状态及机器人权限") from exc
        raise


async def notify(bot: BaseBot, target: str, text: str) -> tuple[str, ...]:
    """Retain every confirmed part of a literal private notification."""
    assert isinstance(bot, Bot)
    try:
        result = await bot.send_private_message(
            target, Message(MessageSegment.text(text))
        )
    except ActionFailed as exc:
        if HTTPStatus.BAD_REQUEST <= exc.status_code < HTTPStatus.INTERNAL_SERVER_ERROR:
            raise RefusedError("平台未接受申请通知") from exc
        raise
    return (
        tuple(value.id for value in result)
        if result and all(value.id for value in result)
        else ()
    )


def reply(event: Event) -> str | None:
    """Read only direct-channel quote identifiers without trusting their authors."""
    if (
        isinstance(event, MessageCreatedEvent)
        and event.channel.type == ChannelType.DIRECT
        and event.reply
    ):
        identity = event.reply.data.get("id")
        return identity if isinstance(identity, str) and identity else None
    return None


def source(bot: BaseBot, event: Event) -> str:
    """Keep operator events distinct across Satori underlying platforms and scenes."""
    assert isinstance(bot, Bot) and isinstance(event, MessageCreatedEvent)
    return json.dumps(
        (bot.platform, bot.self_id, event.get_session_id(), event.message.id)
    )


request_incoming = incoming
request_apply = apply
request_notify = notify
request_reply = reply
request_source = source
