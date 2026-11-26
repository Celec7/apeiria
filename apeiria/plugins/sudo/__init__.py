"""Expose the native sudo command."""

from nonebot.plugin import PluginMetadata

from . import commands as commands
from .operations import Operations as Operations
from .operations import bind_operations as bind_operations
from .tools import bind_access as bind_access
from .tools import execute_submission as execute_submission
from .tools import submission_notice as submission_notice

__plugin_meta__ = PluginMetadata(
    name="sudo",
    description="在指定会话以指定身份触发原生消息",
    usage="sudo [-u 用户] [-c 会话] -- 消息",
    type="application",
)
