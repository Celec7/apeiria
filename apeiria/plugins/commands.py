"""Supply current native input to shipped Alconna commands."""

from typing import override

from nonebot.adapters import Bot, Event
from nonebot.typing import T_State
from nonebot_plugin_alconna import Extension
from nonebot_plugin_alconna.uniseg import UniMessage


class NativeInput(Extension):
    """Read each event without reusing a message-ID-only SDK input cache."""

    @property
    def priority(self) -> int:
        """Provide native input before optional lower-priority message providers."""
        return 0

    @property
    def id(self) -> str:
        """Name this local parser extension without registering a global hook."""
        return "apeiria.native-input"

    @override
    async def message_provider(
        self, event: Event, state: T_State, bot: Bot, use_origin: bool = False
    ) -> UniMessage:
        """Build from the current event so repeated IDs cannot conceal new content."""
        message = getattr(event, "original_message", None) if use_origin else None
        return UniMessage.of(
            event.get_message() if message is None else message, bot=bot
        )
