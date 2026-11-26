"""Observe finite native relay delivery outcomes."""

import asyncio
from collections.abc import Sequence
from typing import Literal

from nonebot.adapters import Message
from nonebot.exception import ActionFailed
from nonebot.log import logger
from nonebot_plugin_alconna.uniseg import (
    Target as UniTarget,
)
from nonebot_plugin_alconna.uniseg import (
    get_exporter,
)

from .routing import Recipient

SEND_TIMEOUT = 30


async def _send(
    recipient: Recipient, message: Message
) -> Literal["sent", "failed", "unknown"]:
    """Send once through the adapter exporter and require confirmed message IDs."""
    exporter = get_exporter(recipient.bot)
    if exporter is None:
        return "failed"
    target = UniTarget(
        recipient.user,
        private=True,
        self_id=recipient.bot.self_id,
        adapter=recipient.bot.type,
        selector=None,
    )
    try:
        async with asyncio.timeout(SEND_TIMEOUT):
            result = await exporter.send_to(target, recipient.bot, message)
    except ActionFailed:
        logger.exception(
            "Relay to Bot {} user {} explicitly refused",
            recipient.bot.self_id,
            recipient.user,
        )
        return "failed"
    except asyncio.CancelledError:
        logger.warning("Relay interrupted; delivery result unknown and not retried")
        raise
    except Exception:  # noqa: BLE001 - unknown effects must not be retried.
        logger.exception(
            "Relay to Bot {} user {} result unknown; no retry",
            recipient.bot.self_id,
            recipient.user,
        )
        return "unknown"
    results = result if isinstance(result, list) else [result]
    confirmed = bool(results)
    try:
        for item in results:
            identity = (
                item.get("message_id")
                if isinstance(item, dict) and "message_id" in item
                else exporter.get_reply(item).id
            )
            if (
                isinstance(identity, bool)
                or not isinstance(identity, (str, int))
                or not str(identity).strip()
            ):
                confirmed = False
    except Exception:  # noqa: BLE001 - an unreadable result cannot confirm delivery.
        logger.exception("Relay API result could not confirm a message identity")
        confirmed = False
    if confirmed:
        return "sent"
    logger.warning(
        "Relay to Bot {} user {} returned no confirmed message identity; no retry",
        recipient.bot.self_id,
        recipient.user,
    )
    return "unknown"


def _summary(outcomes: Sequence[str]) -> str:
    """Report observed target counts without treating partial delivery as success."""
    sent, failed, unknown = (
        outcomes.count(state) for state in ("sent", "failed", "unknown")
    )
    counts = f"成功 {sent}，失败 {failed}，未确认 {unknown}"
    if sent == len(outcomes):
        return f"已发送留言（{counts}）。"
    if failed == len(outcomes):
        return f"留言发送失败（{counts}）。"
    return f"留言未全部确认发送（{counts}），请先核对收件记录，勿重复整条传话。"
