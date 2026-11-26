"""Resolve native request-notice recipients without plugin initialization."""

from typing import TYPE_CHECKING

from apeiria.messaging.adapters.registry import platform_key

if TYPE_CHECKING:
    from nonebot.adapters import Bot

    from apeiria.superusers.service import Superusers

MAX_TARGET_LENGTH = 256


def targets(bot: Bot, superusers: Superusers | None = None) -> tuple[str, ...]:
    """Use bound host authority or native configuration for standalone installs."""
    if superusers is not None:
        values = set(superusers.subjects(str(platform_key(bot))))
    else:
        prefix = bot.adapter.get_name().split(maxsplit=1)[0].lower() + ":"
        values = {
            configured.removeprefix(prefix)
            for configured in bot.config.superusers
            if ":" not in configured or configured.startswith(prefix)
        }
    family = platform_key(bot).family
    for user in tuple(values):
        if not user or len(user) > MAX_TARGET_LENGTH:
            values.discard(user)
            continue
        if family == "qq":
            if (
                not user.isascii()
                or not user.replace("-", "").replace("_", "").isalnum()
            ):
                values.discard(user)
        elif family != "satori" and (not user.isdecimal() or str(int(user)) != user):
            values.discard(user)
    return tuple(sorted(values))


__all__ = ["MAX_TARGET_LENGTH", "targets"]
