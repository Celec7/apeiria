"""Resolve mentions and all-member preflight through Messaging owners."""

from typing import TYPE_CHECKING

from apeiria.messaging.adapters.platforms import content_for, spec_for
from apeiria.messaging.ports import ChannelDirectory
from apeiria.messaging.types import Channel
from apeiria.platforms.values import PlatformKey

if TYPE_CHECKING:
    from nonebot.adapters import Bot

__all__ = ["mention_all_preflight", "resolve_mentions"]


async def mention_all_preflight(bot: Bot, channel: Channel) -> str | None:
    """Delegate protocol checks to the platform content reader."""
    from apeiria.platforms import platform_for_adapter

    platform = platform_for_adapter(bot.type, getattr(bot, "platform", None))
    key = PlatformKey.parse(platform)
    content = spec_for(key).content_spec("mention_all")
    if content is None or getattr(channel, "kind", "group") not in content.scenes:
        return "mention_all_unsupported_platform"
    reader = content_for(key)
    if reader is None or reader.mention_all is None:
        return "mention_all_unsupported_platform"
    return await reader.mention_all(bot, channel)


async def resolve_mentions(
    messages: ChannelDirectory, channel: Channel, mention_ids: dict[str, str]
) -> dict[str, str] | None:
    """Resolve qualified member identities through the shared member owner."""
    if channel.kind != "group":
        return None
    directory = await messages.members(channel, fresh=True)
    if not directory.available or not directory.complete:
        return None
    available = {member.id for member in directory.members}
    pending = set(mention_ids.values())
    if not pending <= available:
        return None
    return {f"{channel.platform}:{member}": member for member in pending}
