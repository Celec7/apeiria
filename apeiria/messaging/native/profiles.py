"""Refresh presentation profiles at the native ingress boundary."""

import asyncio
import time
from typing import Any

from nonebot.log import logger

from apeiria.messaging.ports import ProfileWriter
from apeiria.messaging.types import ChannelProfile, IdentityProfile, Message

PROFILE_TTL_MS = 24 * 60 * 60 * 1000
PROFILE_TIMEOUT_SECONDS = 2


async def enrich_qq(bot: Any, message: Message, profiles: ProfileWriter) -> None:
    """Refresh QQ group and user presentation metadata without blocking facts."""
    if message.direction != "in":
        return
    now = time.time_ns() // 1_000_000
    identity = await profiles.identity_profile(
        message.channel.platform, message.channel.bot, message.sender
    )
    channel = await profiles.channel_profile(message.channel_id)

    group_name = channel.display_name if channel is not None else None
    group_fetched = False
    if message.channel.kind == "group" and not _fresh(channel, now):
        fetched_name = await _group_name(bot, message.channel.target)
        if fetched_name:
            group_name = fetched_name
            group_fetched = True
    if message.channel.kind == "private":
        group_name = message.sender_name or message.sender_nickname or group_name

    avatar = message.sender_avatar or (
        identity.avatar_url if identity is not None else None
    )
    if message.channel.kind == "group" and group_fetched:
        await _save_channel(
            profiles,
            channel,
            ChannelProfile(
                channel_id=message.channel_id,
                display_name=group_name,
                avatar_url=None,
                source="qq.group_info",
                fetched_at_ms=now,
            ),
            now,
        )
    elif message.channel.kind == "private" and (group_name or avatar):
        await _save_channel(
            profiles,
            channel,
            ChannelProfile(
                channel_id=message.channel_id,
                display_name=group_name,
                avatar_url=avatar,
                source="uninfo.qq",
                fetched_at_ms=now,
            ),
            now,
        )

    member_name = (
        message.sender_name
        or message.sender_nickname
        or (identity.display_name if identity is not None else None)
    )
    fetched_member = False
    if not member_name and message.channel.kind == "group":
        member_name = await _member_name(bot, message.channel.target, message.sender)
        fetched_member = bool(member_name)
    if member_name or avatar:
        await _save_identity(
            profiles,
            identity,
            IdentityProfile(
                platform=message.channel.platform,
                bot=message.channel.bot,
                user=message.sender,
                display_name=member_name
                or (identity.display_name if identity is not None else None),
                avatar_url=avatar,
                source="qq.group_member" if fetched_member else "uninfo.qq",
                fetched_at_ms=now,
            ),
            now,
        )


def _fresh(profile: ChannelProfile | IdentityProfile | None, now: int) -> bool:
    """Return whether a profile can satisfy the current presentation read."""
    return bool(
        profile is not None
        and (profile.display_name or profile.avatar_url)
        and now - profile.fetched_at_ms < PROFILE_TTL_MS
    )


async def _save_channel(
    profiles: ProfileWriter,
    current: ChannelProfile | None,
    value: ChannelProfile,
    now: int,
) -> None:
    """Write a channel profile only when it has meaningful new values."""
    if (
        current is not None
        and current.display_name == value.display_name
        and current.avatar_url == value.avatar_url
        and _fresh(current, now)
    ):
        return
    await profiles.save_channel_profile(value)


async def _save_identity(
    profiles: ProfileWriter,
    current: IdentityProfile | None,
    value: IdentityProfile,
    now: int,
) -> None:
    """Write an identity profile only when it has meaningful new values."""
    if (
        current is not None
        and current.display_name == value.display_name
        and current.avatar_url == value.avatar_url
        and now - current.fetched_at_ms < PROFILE_TTL_MS
    ):
        return
    await profiles.save_identity_profile(value)


async def _group_name(bot: Any, group_openid: str) -> str | None:
    """Read one group title with a bounded failure-tolerant query."""
    getter = getattr(bot, "get_group_info", None)
    if not callable(getter):
        return None
    try:
        async with asyncio.timeout(PROFILE_TIMEOUT_SECONDS):
            info = await getter(group_id=group_openid)
        name = getattr(info, "group_name", None)
        return name if isinstance(name, str) and name else None
    except Exception:  # noqa: BLE001 - profiles are optional presentation data.
        logger.debug("QQ group profile lookup failed for {}", group_openid)
        return None


async def _member_name(bot: Any, group_openid: str, member_openid: str) -> str | None:
    """Read one group member display name with a bounded query."""
    getter = getattr(bot, "get_group_member", None)
    if not callable(getter):
        return None
    try:
        async with asyncio.timeout(PROFILE_TIMEOUT_SECONDS):
            info = await getter(group_openid=group_openid, member_openid=member_openid)
        name = getattr(info, "username", None)
        return name if isinstance(name, str) and name else None
    except Exception:  # noqa: BLE001 - profiles are optional presentation data.
        logger.debug(
            "QQ member profile lookup failed for {} in {}",
            member_openid,
            group_openid,
        )
        return None
