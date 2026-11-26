"""Repeat matching native shared messages with bounded, process-local rounds."""

import nonebot
from nonebot.plugin import PluginMetadata

nonebot.require("nonebot_plugin_alconna")

from . import handlers as handlers
from .config import Config

__plugin_meta__ = PluginMetadata(
    name="群聊复读机",
    description="连续相同群消息达到阈值后概率复读一次",
    usage="通过配置设置概率、阈值、冷却及群黑白名单；无需命令。",
    type="application",
    supported_adapters=None,
    config=Config,
)
