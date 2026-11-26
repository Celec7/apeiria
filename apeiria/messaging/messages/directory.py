"""Resolve and query conversation identities under the messaging gate."""

from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apeiria.db import DbWriteGate
from apeiria.db.models import ChannelRow
from apeiria.messaging.subjects.search import search
from apeiria.messaging.subjects.types import Subjects
from apeiria.messaging.types import Channel, ChannelKey, ChannelKind

from . import queries


async def ensure_channel(gate: DbWriteGate, key: ChannelKey) -> Channel:
    """Create a conversation if absent and return its detached identity."""
    async with gate.write() as session:
        row = await _ensure_channel(session, key)
        return queries._channel(row)


async def get_channel(gate: DbWriteGate, channel_id: int) -> Channel | None:
    """Read a conversation without creating it."""
    async with gate.read() as session:
        row = await session.get(ChannelRow, channel_id)
        return queries._channel(row) if row is not None else None


async def channels(
    gate: DbWriteGate,
    platform: str | None = None,
    *,
    bot: str | None = None,
    kind: ChannelKind | None = None,
    target: str | None = None,
    parent: str | None = None,
    after: int = 0,
    limit: int = 100,
) -> tuple[Channel, ...]:
    """Read a bounded page of conversations in stable identity order."""
    queries._bounds(after, limit)
    query = select(ChannelRow).where(ChannelRow.id > after)
    if platform is not None:
        query = query.where(ChannelRow.platform == platform)
    for column, value in (
        (ChannelRow.bot, bot),
        (ChannelRow.kind, kind),
        (ChannelRow.target, target),
        (ChannelRow.parent, parent),
    ):
        if value is not None:
            query = query.where(column == value)
    async with gate.read() as session:
        rows = await session.scalars(query.order_by(ChannelRow.id).limit(limit))
        return tuple(queries._channel(row) for row in rows)


async def subjects(
    gate: DbWriteGate,
    query: str = "",
    *,
    kind: Literal["user", "channel"],
    platform: str | None = None,
    bot: str | None = None,
    limit: int = 50,
) -> Subjects:
    """Search finite local identity candidates without creating directory state."""
    return await search(gate, query, kind=kind, platform=platform, bot=bot, limit=limit)


async def _ensure_channel(session: AsyncSession, key: ChannelKey) -> ChannelRow:
    """Resolve a channel within an owner's existing write transaction."""
    row = await session.scalar(
        select(ChannelRow).where(
            ChannelRow.platform == key.platform,
            ChannelRow.bot == key.bot,
            ChannelRow.kind == key.kind,
            ChannelRow.target == key.target,
            ChannelRow.parent == key.parent,
        )
    )
    if row is None:
        row = ChannelRow(**key.model_dump())
        session.add(row)
        await session.flush()
    return row
