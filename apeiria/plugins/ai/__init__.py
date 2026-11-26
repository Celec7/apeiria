"""Provide native AI message admission backed by the application's Harness."""

from nonebot.plugin import PluginMetadata

from . import control as control
from . import handlers as handlers
from .config import Config

__plugin_meta__ = PluginMetadata(
    name="AI 对话",
    description="在当前会话中与 AI 交流",
    usage=(
        "启用 AI 后支持私聊、@、引用、普通群聊和未被原生插件阻断的前缀消息。"
        "超级用户可使用 persona、reset、stop 控制当前会话。"
    ),
    type="application",
    supported_adapters=None,
    config=Config,
)
