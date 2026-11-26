"""Revoke native bot messages after platform authorship and scope verification."""

import nonebot
from nonebot.plugin import PluginMetadata

nonebot.require("nonebot_plugin_alconna")

from . import commands as commands
from .config import Config

__plugin_meta__ = PluginMetadata(
    name="撤回消息",
    description="引用当前会话的机器人消息，发送撤回或 revoke",
    usage="回复当前 Bot 发出的消息并发送「撤回/revoke」，也支持当前命令起始符。",
    type="application",
    config=Config,
    supported_adapters={
        "~onebot.v11",
        "~onebot.v12",
        "~satori",
        "~milky",
        "~discord",
        "~qq",
        "~feishu",
    },
)
