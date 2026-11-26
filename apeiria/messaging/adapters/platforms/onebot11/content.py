"""Read OneBot V11 native content fields."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nonebot.log import logger

from apeiria.messaging.adapters.content import ContentReader, ReplyRead
from apeiria.messaging.adapters.content_support import (
    everyone,
    media,
    quota_code,
    reply,
    target,
)
from apeiria.messaging.types import Segment

if TYPE_CHECKING:
    from nonebot.adapters import Bot

    from apeiria.messaging.types import Channel, ChannelKey


def mention(part: Segment) -> tuple[Any, ...] | None:
    """Read OneBot V11's explicit user or all-member at segment."""
    if part.type != "at":
        return None
    return everyone() if part.data.get("qq") == "all" else target(part, "qq")


def read_media(part: Segment) -> Any:
    """Read OneBot V11 media using its explicit file key."""
    return media(part, keys=("file",))


def read_reply(part: Segment, channel: ChannelKey) -> ReplyRead:
    """Read OneBot V11's explicit reply identifier."""
    value, in_scope = reply(part, channel, part_type="reply", key="id")
    return ReplyRead(value, in_scope)


def children(part: Segment) -> Any:
    """Read OneBot forwarded-node content when explicitly present."""
    return part.data.get("content") if part.type == "node" else None


async def mention_all(bot: Bot, channel: Channel) -> str | None:
    """Check OneBot's member role and implementation-provided remaining quota."""
    from nonebot.adapters.onebot.v11 import Bot as NativeBot

    if not isinstance(bot, NativeBot):
        return "mention_all_unsupported_platform"
    if (
        not channel.target.isascii()
        or not channel.target.isdecimal()
        or not bot.self_id.isascii()
        or not bot.self_id.isdecimal()
    ):
        return "mention_all_identity_unavailable"
    try:
        member = await bot.call_api(
            "get_group_member_info",
            group_id=int(channel.target),
            user_id=int(bot.self_id),
            no_cache=True,
        )
    except Exception as exc:  # noqa: BLE001 - no message effect has started.
        logger.warning(
            "Could not verify OneBot broadcast permission: {}", type(exc).__name__
        )
        return "mention_all_permission_unavailable"
    if not isinstance(member, dict) or member.get("role") not in {"owner", "admin"}:
        return "mention_all_permission_denied"
    try:
        value = await bot.call_api(
            "get_group_at_all_remain", group_id=int(channel.target)
        )
    except Exception as exc:  # noqa: BLE001 - unsupported queries stay closed.
        logger.warning(
            "Could not verify OneBot broadcast quota: {}", type(exc).__name__
        )
        return "mention_all_quota_unavailable"
    return quota_code(value)


READER = ContentReader(
    mention=mention,
    media=read_media,
    reply=read_reply,
    children=children,
    mention_all=mention_all,
)
