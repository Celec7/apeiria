"""Verify feishu revoke targets at the platform boundary."""

import asyncio
from typing import Any, Literal

from nonebot.adapters import Bot, Event
from nonebot.log import logger

API_TIMEOUT = 30


def _feishu_outcome(value: Any) -> Literal["done", "failed", "unknown"]:
    """Distinguish explicit business rejection from an unrecognized response."""
    if not isinstance(value, dict) or type(value.get("code")) is not int:
        return "unknown"
    return "done" if value["code"] == 0 else "failed"


async def revoke_target(  # noqa: PLR0911 - ordered native checks.
    bot: Bot, event: Event
) -> str | None:
    """Verify business success and one current-app message in the current chat."""
    from nonebot.adapters.feishu import Bot as FeishuBot
    from nonebot.adapters.feishu.event import MessageEvent
    from nonebot.adapters.feishu.models import ReplyResponse

    if not (isinstance(bot, FeishuBot) and isinstance(event, MessageEvent)):
        return None
    identity = event.event.message.parent_id
    if not identity:
        return None
    try:
        async with asyncio.timeout(API_TIMEOUT):
            response = await bot.get_msg(identity)
        if _feishu_outcome(response) != "done":
            return None
        parsed = ReplyResponse.model_validate(response)
    except Exception:  # noqa: BLE001 - unverified lookups cannot authorize deletion.
        logger.exception("Feishu reference lookup unconfirmed; no deletion attempted")
        return None
    matches = [value for value in parsed.data.items if value.message_id == identity]
    if len(matches) != 1:
        return None
    value = matches[0]
    if (
        value.deleted
        or value.chat_id != event.event.message.chat_id
        or value.sender.id_type != "app_id"
        or value.sender.sender_type != "app"
        or value.sender.id != bot.bot_config.app_id
        or value.sender.tenant_key != event.header.tenant_key
    ):
        return None
    return identity


def revoke_trigger(bot: Bot, event: Event) -> str | None:
    """Read the command message identity."""
    from nonebot.adapters.feishu.event import MessageEvent

    del bot
    return event.event.message.message_id if isinstance(event, MessageEvent) else None
