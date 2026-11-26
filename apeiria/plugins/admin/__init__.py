"""Provide native superuser commands and the application-owned restart boundary."""

import nonebot
from nonebot.plugin import PluginMetadata

nonebot.require("nonebot_plugin_alconna")

from .commands import admin, restart, session, status
from .commands import bind_claims as bind_claims
from .commands import bind_restart as bind_restart
from .commands import claim as claim
from .config import Config

__plugin_meta__ = PluginMetadata(
    name="管理",
    description="超级用户状态、会话信息及统一重启命令",
    usage="\n\n".join(
        matcher.command().get_help() for matcher in (admin, status, session, restart)
    ),
    type="application",
    config=Config,
    supported_adapters=None,
)
