"""Build detached recall facts and locate scoped deletion evidence."""

from typing import Any

from apeiria.messaging.native.observation import snapshot
from apeiria.messaging.native.session import channel
from apeiria.messaging.types import ChannelKey, NewRecall

__all__ = ["fact", "locate"]


def fact(
    bot: Any,
    event: Any,
    scene: Any,
    target: str,
    *,
    operator: str | int | None = None,
    occurred_at_ms: int | None = None,
    platform: str | None = None,
) -> NewRecall:
    """Detach one deletion fact without retaining the native event."""
    return NewRecall(
        channel=channel(bot, scene, platform=platform),
        external_id=target,
        operator=None if operator in (None, "") else str(operator),
        occurred_at_ms=occurred_at_ms,
        observation=snapshot(
            "event", event.model_dump(mode="python", exclude_unset=True)
        ),
    )


async def locate(
    messages: Any,
    platform: str,
    bot_id: str,
    identity: str,
    *,
    target: str | None = None,
) -> tuple[ChannelKey, ...]:
    """Return the persisted scope keys for one confirmed deletion identity."""
    keys = await messages.locate(platform, bot_id, identity, target=target)
    return tuple(dict.fromkeys(keys))
