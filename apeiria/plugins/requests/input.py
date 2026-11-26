"""Supply current native input without a global message-ID cache."""

from typing import override

from nonebot.adapters import Bot, Event
from nonebot.typing import T_State
from nonebot_plugin_alconna import Extension
from nonebot_plugin_alconna.uniseg import UniMessage


class Input(Extension):
    """Read the current native event without sharing message-ID-only SDK caches."""

    @property
    def priority(self) -> int:
        """Read native input before optional lower-priority providers."""
        return 0

    @property
    def id(self) -> str:
        """Identify this plugin-local input provider."""
        return "requests.native-input"

    @override
    async def message_provider(
        self, event: Event, state: T_State, bot: Bot, use_origin: bool = False
    ) -> UniMessage:
        """Isolate native input before SDK builders can normalize it in place."""
        return UniMessage.of(event.get_message().copy(), bot=bot)
