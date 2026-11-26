"""Parse only the outer sudo command and retain the original message segments."""

import re

from arclet.alconna import Alconna, Args, CommandMeta, Option
from nonebot.adapters import Bot, Event
from nonebot.typing import T_State
from nonebot_plugin_alconna import At, Extension, UniMessage
from nonebot_plugin_alconna.uniseg import Text

BODY_KEY = "apeiria:sudo:body"
_SEPARATOR = re.compile(r"(?<!\S)--(?=\s|$)")


def command() -> Alconna:
    """Declare the same address options for native and Agent callers."""
    return Alconna(
        "sudo",
        Option("-u", Args["user", At | str]),
        Option("-c", Args["channel", At | str]),
        meta=CommandMeta(
            description="在指定会话以指定身份触发原生消息",
            usage="sudo [-u 用户] [-c 会话] -- 消息",
        ),
    )


def split(message: UniMessage) -> tuple[UniMessage, UniMessage] | None:
    """Locate a standalone delimiter without reassembling the inner message."""
    for index, segment in enumerate(message):
        if not isinstance(segment, Text) or not (
            found := _SEPARATOR.search(segment.text)
        ):
            continue
        start = found.end()
        if segment.text[start : start + 1].isspace():
            start += 1
        return (
            UniMessage([*message[:index], segment[: found.start()]]),
            UniMessage([segment[start:], *message[index + 1 :]]),
        )
    return None


class OriginalInput(Extension):
    """Expose the outer command as Alconna input and retain the body in state."""

    @property
    def id(self) -> str:
        """Identify the extension inside this command."""
        return "apeiria.sudo.original"

    @property
    def priority(self) -> int:
        """Read input before other extensions can normalize the payload."""
        return 0

    async def message_provider(
        self,
        event: Event,
        state: T_State,
        bot: Bot,
        use_origin: bool = False,  # noqa: FBT001, FBT002 - Alconna callback.
    ) -> UniMessage | None:
        """Preserve the original body independently of Alconna's argument tokens."""
        del use_origin
        if event.get_type() != "message":
            return None
        original = getattr(event, "original_message", None)
        message = UniMessage.of(
            original if original is not None else event.get_message(), bot=bot
        )
        if (parts := split(message)) is not None:
            state[BODY_KEY] = parts[1]
            return parts[0]
        return message
