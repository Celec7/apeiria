"""Resolve explicit native relay recipients."""

from dataclasses import dataclass

import nonebot
from nonebot.adapters import Bot
from pydantic import ValidationError

from apeiria.platforms import platform_for_adapter
from apeiria.superusers.service import Superusers

from .config import MAX_TARGETS, Options, Target


@dataclass(frozen=True)
class Recipient:
    """Bind one resolved native Bot to a private destination before admission."""

    bot: Bot
    user: str


def _owners(source: Bot, authority: Superusers) -> list[Target]:
    """Resolve only canonical native superuser identities on the source platform."""
    try:
        platform = platform_for_adapter(source.type, getattr(source, "platform", None))
    except ValueError:
        return []
    definitions = []
    for user in authority.subjects(platform):
        try:
            definitions.append(Target(platform=platform, user=user))
        except ValidationError:
            continue
    return definitions


def _targets(
    source: Bot, options: Options, authority: Superusers
) -> tuple[Recipient, ...]:
    """Resolve every destination before effects and reject ambiguous Bot routing."""
    definitions = list(options.targets) or _owners(source, authority)
    result = {}
    for target in definitions:
        candidates = [
            bot
            for bot in nonebot.get_bots().values()
            if _platform(bot) == target.platform
        ]
        if target.bot is not None:
            candidates = [bot for bot in candidates if bot.self_id == target.bot]
        elif _platform(source) == target.platform:
            candidates = [source]
        if len(candidates) != 1:
            reason = "目标 Bot 不在线或存在多个候选，请显式配置目标 bot"
            raise ValueError(reason)
        bot = candidates[0]
        result[bot.type, bot.self_id, target.user] = Recipient(bot, target.user)
    if len(result) > MAX_TARGETS:
        reason = "一次传话最多支持 32 个不同目标"
        raise ValueError(reason)
    if not result:
        reason = "没有可用传话目标，请配置同平台超级用户或 relay.targets"
        raise ValueError(reason)
    return tuple(result.values())


def _platform(bot: Bot) -> str:
    """Resolve a connected Bot through the shared canonical platform mapping."""
    return platform_for_adapter(bot.type, getattr(bot, "platform", None))
