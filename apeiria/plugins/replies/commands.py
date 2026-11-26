"""Expose a native superuser command for atomic external rule reloads."""

from typing import override

from arclet.alconna import Alconna, Subcommand
from nonebot import get_plugin_config
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot.permission import SUPERUSER
from nonebot.typing import T_State
from nonebot_plugin_alconna import Extension, on_alconna
from nonebot_plugin_alconna.uniseg import UniMessage

from .config import Config
from .rules import RulesError, reload


class Input(Extension):
    """Read the current native event without sharing message-ID-only SDK caches."""

    @property
    def priority(self) -> int:
        """Read native input before optional lower-priority providers."""
        return 0

    @property
    def id(self) -> str:
        """Identify this plugin-local input provider."""
        return "replies.native-input"

    @override
    async def message_provider(
        self, event: Event, state: T_State, bot: Bot, use_origin: bool = False
    ) -> UniMessage:
        """Isolate native input before SDK builders can normalize it in place."""
        return UniMessage.of(event.get_message().copy(), bot=bot)


command = on_alconna(
    Alconna("replies", Subcommand("reload")),
    permission=SUPERUSER,
    use_cmd_start=True,
    use_origin=False,
    use_cmd_sep=False,
    extensions=[Input],
    priority=get_plugin_config(Config).replies.command_priority,
    block=True,
)


@command.assign("reload")
async def reload_rules() -> None:
    """Report atomic activation separately from a failed candidate load."""
    try:
        values = await reload()
    except RulesError as exc:
        logger.warning("Reply rule reload rejected; active rules unchanged: {}", exc)
        await command.finish(f"规则重载失败，保留当前规则：{exc}")
    await command.finish(f"已加载 {len(values)} 条回复规则。")
