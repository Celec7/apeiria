"""Relay native command bodies to explicit private recipients without retrying."""

import nonebot
from nonebot.plugin import PluginMetadata

nonebot.require("nonebot_plugin_alconna")

from .commands import relay
from .config import Config
from .media import bind_attachments as bind_attachments

__plugin_meta__ = PluginMetadata(
    name="传话",
    description="向配置的私聊目标留言，默认发送给同平台超级用户",
    usage=relay.command().get_help(),
    type="application",
    supported_adapters=None,
    config=Config,
)
