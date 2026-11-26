"""Build platform-neutral operation contexts from live native events."""

from typing import TYPE_CHECKING

from apeiria.messaging.adapters.contracts import (
    NativeHandles,
    OperationContext,
)
from apeiria.messaging.adapters.registry import platform_key
from apeiria.platforms.values import SceneRef

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event

__all__ = ["event_context"]


def event_context(bot: Bot, event: Event) -> OperationContext:
    """Read one event's scene without retaining SDK objects in core values.

    Raises:
        ValueError: If the Adapter cannot expose a portable destination.
    """
    from nonebot_plugin_alconna.uniseg import get_target

    target = get_target(event=event, bot=bot)
    kind = (
        "private"
        if target.private
        else "channel"
        if target.channel or target.parent_id
        else "group"
    )
    scene = SceneRef(kind, target.id, target.parent_id or "")
    return OperationContext(
        platform=platform_key(bot),
        bot_id=bot.self_id,
        scene=scene,
        handles=NativeHandles(bot=bot, event=event),
    )
