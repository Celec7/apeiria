"""Reply to configured native messages with validated text or local images."""

import nonebot
from nonebot.plugin import PluginMetadata

nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_localstore")

from . import commands as commands
from . import handlers as handlers
from .config import Config
from .rules import start as start

__plugin_meta__ = PluginMetadata(
    name="触发回复",
    description="按插件数据目录中的规则自动回复文字或图片",
    usage=(
        "规则放在 LocalStore 插件数据目录下的 rules/；"
        "超级用户使用 replies reload 重载。"
    ),
    type="application",
    config=Config,
    supported_adapters=None,
)
