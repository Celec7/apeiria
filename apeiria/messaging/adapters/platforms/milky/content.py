"""Read Milky native content fields."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nonebot.log import logger

from apeiria.messaging.adapters.content import ContentReader, ReplyRead
from apeiria.messaging.adapters.content_support import (
    everyone,
    media,
    reply,
    target,
)
from apeiria.messaging.types import Segment

if TYPE_CHECKING:
    from nonebot.adapters import Bot

    from apeiria.messaging.types import Channel, ChannelKey


def mention(part: Segment) -> tuple[Any, ...] | None:
    """Preserve Milky's native zero-valued all-member mention semantics."""
    if part.type == "mention_all" or (
        part.type == "mention"
        and part.data.get("user_id") == 0
        and not isinstance(part.data.get("user_id"), bool)
    ):
        return everyone()
    return target(part, "user_id") if part.type == "mention" else None


def read_media(part: Segment) -> Any:
    """Read Milky media from its resource identity or temporary URL."""
    return media(part, keys=("resource_id",), urls=("temp_url", "uri"))


def read_reply(part: Segment, channel: ChannelKey) -> ReplyRead:
    """Read Milky's sequence-based reply identity."""
    value, in_scope = reply(part, channel, part_type="reply", key="message_seq")
    return ReplyRead(value, in_scope)


async def mention_all(bot: Bot, channel: Channel) -> str | None:
    """Verify Milky role while keeping unknown broadcast quota closed."""
    from nonebot.adapters.milky import Bot as NativeBot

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
        member = await bot.get_group_member_info(
            group_id=int(channel.target),
            user_id=int(bot.self_id),
            no_cache=True,
        )
    except Exception as exc:  # noqa: BLE001 - no message effect has started.
        logger.warning(
            "Could not verify Milky broadcast permission: {}", type(exc).__name__
        )
        return "mention_all_permission_unavailable"
    if member.role not in {"owner", "admin"}:
        return "mention_all_permission_denied"
    return "mention_all_quota_unavailable"


READER = ContentReader(
    mention=mention,
    media=read_media,
    reply=read_reply,
    reply_namespace="sequence",
    mention_all=mention_all,
)
