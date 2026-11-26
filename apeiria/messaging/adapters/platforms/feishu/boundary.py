"""Decode Feishu business confirmations without guessing recipient namespaces."""

import asyncio
import re
from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.base import Confirmation, message_id

if TYPE_CHECKING:
    from nonebot.adapters import Bot as BaseBot
    from nonebot.adapters import Event
    from nonebot.adapters.feishu import Bot, Message
    from nonebot_plugin_uninfo import Scene

    from apeiria.messaging.native.capture import Details

LOOKUP_TIMEOUT = 2


def details(bot: BaseBot, event: Event) -> Details:
    """Preserve Feishu's official sender category without profile lookups."""
    from nonebot.adapters.feishu import Bot
    from nonebot.adapters.feishu.event import MessageEvent

    from apeiria.messaging.native.capture import Details

    if not isinstance(bot, Bot) or not isinstance(event, MessageEvent):
        return Details()
    return Details(sender_bot_confirmed=event.event.sender.sender_type == "app")


def _payload(value: Any) -> dict[str, Any] | None:
    """Accept only an explicit integer-zero business response with data."""
    if not isinstance(value, dict):
        return None
    code = value.get("code")
    data = value.get("data")
    return (
        data
        if isinstance(code, int)
        and not isinstance(code, bool)
        and code == 0
        and isinstance(data, dict)
        else None
    )


async def _scene(bot: Bot, namespace: str, target: str) -> Scene:
    """Use OpenID peers or current, verified chat modes without profile queries."""
    from nonebot.adapters.feishu.event import GroupMessageEvent, PrivateMessageEvent
    from nonebot.matcher import current_bot, current_event
    from nonebot_plugin_uninfo import Scene, SceneType

    if namespace == "open_id":
        return Scene(target, SceneType.PRIVATE)
    if namespace != "chat_id":
        reason = "Feishu recipient namespace cannot be normalized to OpenID"
        raise ValueError(reason)
    event = current_event.get(None) if current_bot.get(None) is bot else None
    if (
        isinstance(event, (PrivateMessageEvent, GroupMessageEvent))
        and event.header.app_id == bot.bot_config.app_id
        and event.event.message.chat_id == target
    ):
        if isinstance(event, GroupMessageEvent):
            return Scene(target, SceneType.GROUP)
        if event.get_user_id() != bot.self_id:
            return Scene(event.get_user_id(), SceneType.PRIVATE)
    async with asyncio.timeout(LOOKUP_TIMEOUT):
        info = _payload(await bot.call_api(f"im/v1/chats/{target}", method="GET"))
    if info is not None and info.get("chat_mode") in {"group", "topic"}:
        return Scene(target, SceneType.GROUP)
    reason = "Feishu chat has no confirmed group mode or OpenID peer"
    raise ValueError(reason)


def _message(data: dict[str, Any]) -> Message:
    """Project REST OpenID mentions without inventing missing gateway user IDs."""
    from nonebot.adapters.feishu import Message, MessageSegment

    message = Message.deserialize(data["body"]["content"], None, data["msg_type"])
    mentions = {
        item["key"]: item["id"]
        for item in data.get("mentions", [])
        if isinstance(item, dict)
        and item.get("id_type") == "open_id"
        and isinstance(item.get("key"), str)
        and item["key"].startswith("@")
        and isinstance(item.get("id"), str)
        and item["id"]
    }
    if data["msg_type"] != "text" or not mentions:
        return message
    pattern = (
        "("
        + "|".join(re.escape(key) for key in sorted(mentions, key=len, reverse=True))
        + ")"
    )
    result = Message()
    for segment in message:
        if segment.type != "text":
            result.append(segment)
            continue
        for part in re.split(pattern, segment.data["text"]):
            if part:
                result.append(
                    MessageSegment.at(mentions[part])
                    if part in mentions
                    else MessageSegment.text(part)
                )
    return result


async def outgoing(
    bot: BaseBot, data: dict[str, Any], result: Any
) -> tuple[Confirmation, ...]:
    """Keep business errors, API returns and unsupported identity types unchanged."""
    from nonebot.adapters.feishu import Bot

    if not isinstance(bot, Bot):
        return ()
    confirmed = _payload(result)
    if (
        confirmed is None
        or (identity := message_id(confirmed.get("message_id"))) is None
    ):
        return ()
    params = data.get("params") or data.get("query") or {}
    request = data.get("json") or data.get("body") or {}
    target = message_id(request.get("receive_id"))
    namespace = params.get("receive_id_type")
    if target is None or not isinstance(namespace, str):
        return ()
    if namespace == "chat_id" and confirmed.get("chat_id") != target:
        reason = "Feishu confirmation returned a different destination"
        raise ValueError(reason)
    sender = confirmed.get("sender")
    if sender is not None:
        expected = {"app_id": bot.bot_config.app_id, "open_id": bot.self_id}
        if (
            not isinstance(sender, dict)
            or sender.get("id_type") not in expected
            or sender.get("id") != expected[sender["id_type"]]
        ):
            reason = "Feishu confirmation returned a different sender"
            raise ValueError(reason)
    timestamp = confirmed.get("create_time")
    if isinstance(timestamp, str) and timestamp.isdecimal():
        timestamp = int(timestamp)
    sent_at = (
        timestamp
        if isinstance(timestamp, int)
        and not isinstance(timestamp, bool)
        and timestamp >= 0
        else None
    )
    message = _message(confirmed)
    return (
        Confirmation(
            await _scene(bot, namespace, target),
            message,
            identity,
            sent_at_ms=sent_at,
            reply_to=message_id(confirmed.get("parent_id")),
        ),
    )


async def confirm(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    *,
    catalog: object = None,
) -> tuple[Confirmation, ...] | None:
    """Return Feishu send confirmations through the shared boundary."""
    del catalog
    if api != "im/v1/messages" or data.get("method", "").upper() != "POST":
        return None
    return await outgoing(bot, data, result)
