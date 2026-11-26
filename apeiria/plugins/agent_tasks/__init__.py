"""Expose scheduled Agent tasks through a native NoneBot command plugin."""

from nonebot.plugin import PluginMetadata

from . import commands as commands

__plugin_meta__ = PluginMetadata(
    name="定时 Agent 任务",
    description="在当前会话中创建、查看和取消定时 Agent 任务",
    usage=(
        "agent-task add <含时区的 ISO 时间> <任务内容>；"
        "agent-task list；agent-task cancel <完整任务 ID>。"
    ),
    type="application",
    supported_adapters=None,
)
