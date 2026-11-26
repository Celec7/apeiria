"""Show adapter-compatible help from the native loaded plugin metadata."""

import nonebot
from nonebot.plugin import PluginMetadata

from apeiria.superusers.service import Superusers

nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_localstore")

from .api import PluginDirectory as PluginDirectory
from .commands import help_command
from .config import Config
from .menu import bind_access as bind_access
from .tools import register_plugin_info

__plugin_meta__ = PluginMetadata(
    name="命令帮助",
    description="查看已加载插件的功能和用法",
    usage=help_command.command().get_help(),
    config=Config,
    type="application",
    supported_adapters=None,
)


def bind_tools(superusers: Superusers) -> None:
    """Register read-only plugin queries on the explicitly assembled Harness."""
    register_plugin_info(PluginDirectory(superusers))
