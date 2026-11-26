"""Read and replace mutable conversation and identity presentation metadata."""

from collections.abc import Iterable

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from apeiria.db import DbWriteGate
from apeiria.db.models import ChannelProfileRow, IdentityProfileRow
from apeiria.messaging.types import ChannelProfile, IdentityProfile


async def channel_profile(gate: DbWriteGate, channel_id: int) -> ChannelProfile | None:
    """Read one conversation profile without creating metadata."""
    async with gate.read() as session:
        row = await session.get(ChannelProfileRow, channel_id)
        return _channel_profile(row) if row is not None else None


async def channel_profiles(
    gate: DbWriteGate, channel_ids: Iterable[int]
) -> dict[int, ChannelProfile]:
    """Read the requested conversation profiles in one bounded query."""
    ids = tuple(dict.fromkeys(channel_ids))
    if not ids:
        return {}
    async with gate.read() as session:
        rows = await session.scalars(
            select(ChannelProfileRow).where(ChannelProfileRow.channel_id.in_(ids))
        )
        return {row.channel_id: _channel_profile(row) for row in rows}


async def identity_profile(
    gate: DbWriteGate, platform: str, bot: str, user: str
) -> IdentityProfile | None:
    """Read one user's current presentation metadata."""
    async with gate.read() as session:
        row = await session.get(IdentityProfileRow, (platform, bot, user))
        return _identity_profile(row) if row is not None else None


async def identity_profiles(
    gate: DbWriteGate, values: Iterable[tuple[str, str, str]]
) -> dict[tuple[str, str, str], IdentityProfile]:
    """Read the requested user presentation profiles in one bounded query."""
    keys = tuple(dict.fromkeys(values))
    if not keys:
        return {}
    async with gate.read() as session:
        rows = await session.scalars(
            select(IdentityProfileRow).where(
                tuple_(
                    IdentityProfileRow.platform,
                    IdentityProfileRow.bot,
                    IdentityProfileRow.user,
                ).in_(keys)
            )
        )
        return {
            (row.platform, row.bot, row.user): _identity_profile(row) for row in rows
        }


async def save_channel_profile(gate: DbWriteGate, value: ChannelProfile) -> None:
    """Replace a conversation profile with the observed presentation values."""
    async with gate.write() as session:
        await _replace_channel(session, value)


async def save_identity_profile(gate: DbWriteGate, value: IdentityProfile) -> None:
    """Replace a user's presentation profile with the observed values."""
    async with gate.write() as session:
        await _replace_identity(session, value)


async def _replace_channel(session: AsyncSession, value: ChannelProfile) -> None:
    """Write one detached conversation profile inside an owner transaction."""
    row = await session.get(ChannelProfileRow, value.channel_id)
    if row is None:
        session.add(
            ChannelProfileRow(
                channel_id=value.channel_id,
                display_name=value.display_name,
                avatar_url=value.avatar_url,
                source=value.source,
                fetched_at_ms=value.fetched_at_ms,
            )
        )
        return
    row.display_name = value.display_name
    row.avatar_url = value.avatar_url
    row.source = value.source
    row.fetched_at_ms = value.fetched_at_ms


async def _replace_identity(session: AsyncSession, value: IdentityProfile) -> None:
    """Write one detached user profile inside an owner transaction."""
    row = await session.get(IdentityProfileRow, (value.platform, value.bot, value.user))
    if row is None:
        session.add(
            IdentityProfileRow(
                platform=value.platform,
                bot=value.bot,
                user=value.user,
                display_name=value.display_name,
                avatar_url=value.avatar_url,
                source=value.source,
                fetched_at_ms=value.fetched_at_ms,
            )
        )
        return
    row.display_name = value.display_name
    row.avatar_url = value.avatar_url
    row.source = value.source
    row.fetched_at_ms = value.fetched_at_ms


def _channel_profile(row: ChannelProfileRow) -> ChannelProfile:
    """Copy one profile row into a detached value."""
    return ChannelProfile(
        channel_id=row.channel_id,
        display_name=row.display_name,
        avatar_url=row.avatar_url,
        source=row.source,
        fetched_at_ms=row.fetched_at_ms,
    )


def _identity_profile(row: IdentityProfileRow) -> IdentityProfile:
    """Copy one identity row into a detached value."""
    return IdentityProfile(
        platform=row.platform,
        bot=row.bot,
        user=row.user,
        display_name=row.display_name,
        avatar_url=row.avatar_url,
        source=row.source,
        fetched_at_ms=row.fetched_at_ms,
    )
