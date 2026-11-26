"""Handle platform applications as a native NoneBot plugin."""

import nonebot
from nonebot.plugin import PluginMetadata

nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_localstore")
nonebot.require("nonebot_plugin_uninfo")

from . import capture as capture
from .commands import command
from .config import Config
from .service import SUPPORTED

__plugin_meta__ = PluginMetadata(
    name="申请处理",
    description="通知主人并通过引用回复处理好友和群申请",
    usage=command.command().get_help() + "\n引用通知回复：同意 / 拒绝 [理由]。",
    type="application",
    config=Config,
    supported_adapters=SUPPORTED,
)
