"""Expose fixed reminders through native NoneBot command and driver hooks."""

import nonebot
from nonebot.adapters import Bot
from nonebot.plugin import PluginMetadata

from apeiria.reminders import get_reminder_service

from . import commands as commands

__plugin_meta__ = PluginMetadata(
    name="定时提醒",
    description="在当前会话中创建、查看和取消固定提醒",
    usage=(
        "remind add <含时区的 ISO 时间> <提醒内容>；"
        "remind list；remind cancel <完整提醒 ID>。"
    ),
    type="application",
    supported_adapters=None,
)


@nonebot.get_driver().on_startup
async def start_reminders() -> None:
    """Start persisted reminders through the native driver lifecycle."""
    await get_reminder_service().start()


@nonebot.get_driver().on_shutdown
async def close_reminders() -> None:
    """Join reminder scheduling and any active native delivery."""
    await get_reminder_service().close()


@nonebot.get_driver().on_bot_connect
async def wake_reminders(_: Bot) -> None:
    """Resume deferred reminders when the native Bot can deliver messages."""
    get_reminder_service().wake()
