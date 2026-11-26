"""Receive native request events through the common workflow."""

import nonebot
from nonebot.adapters import Bot, Event
from nonebot.log import logger

from .config import Config
from .runtime import requests

incoming = nonebot.on_request(
    priority=nonebot.get_plugin_config(Config).requests.capture_priority, block=False
)
notices = nonebot.on_notice(
    priority=nonebot.get_plugin_config(Config).requests.capture_priority, block=False
)


@incoming.handle()
@notices.handle()
async def capture(bot: Bot, event: Event) -> None:
    """Keep capture and admitted effects owned after the native handler returns."""
    if not nonebot.get_plugin_config(Config).requests.enabled:
        return
    try:
        await requests.own(requests.receive(bot, event))
    except Exception:  # noqa: BLE001 - report storage failure without replaying effects.
        logger.exception("Request processing stopped; inspect records before retrying")
