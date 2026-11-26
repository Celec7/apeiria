"""Persist confirmed deletion evidence inside Messaging write transactions."""

import time
from typing import TYPE_CHECKING

from sqlalchemy import select, update

from apeiria.db.models import ChannelRow, MessageRecallRow, MessageRow
from apeiria.messaging._parse import CHANNEL_KIND, RECALL_KIND
from apeiria.messaging.types import ChannelKey, Recall

from . import directory as channels
from . import queries

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from apeiria.db import DbWriteGate
    from apeiria.messaging.types import NewRecall


def value(row: MessageRecallRow, channel: ChannelRow) -> Recall:
    """Detach recall metadata without exposing raw payloads through streams."""
    return Recall(
        id=row.id,
        channel_id=row.channel_id,
        channel=ChannelKey(
            platform=channel.platform,
            bot=channel.bot,
            kind=CHANNEL_KIND.validate_python(channel.kind),
            target=channel.target,
            parent=channel.parent,
        ),
        external_id=row.external_id,
        kind=RECALL_KIND.validate_python(row.kind),
        operator=row.operator,
        occurred_at_ms=row.occurred_at_ms,
        created_at_ms=row.created_at_ms,
    )


async def record(session: AsyncSession, channel: ChannelRow, fact: NewRecall) -> Recall:
    """Commit one source observation and its status projection atomically."""
    row = await session.scalar(
        select(MessageRecallRow).where(
            MessageRecallRow.channel_id == channel.id,
            MessageRecallRow.external_id == fact.external_id,
            MessageRecallRow.kind == fact.observation.kind,
        )
    )
    if row is None:
        cleared = await session.scalar(
            select(MessageRow.id)
            .where(
                MessageRow.channel_id == channel.id,
                MessageRow.external_id == fact.external_id,
                MessageRow.cleared.is_(True),
            )
            .limit(1)
        )
        row = MessageRecallRow(
            channel_id=channel.id,
            external_id=fact.external_id,
            kind=fact.observation.kind,
            operator=fact.operator,
            occurred_at_ms=fact.occurred_at_ms,
            created_at_ms=time.time_ns() // 1_000_000,
            observation=None
            if cleared is not None
            else fact.observation.model_dump(mode="json"),
        )
        session.add(row)
        await session.flush()
    await session.execute(
        update(MessageRow)
        .where(
            MessageRow.channel_id == channel.id,
            MessageRow.external_id == fact.external_id,
        )
        .values(recalled=True)
    )
    return value(row, channel)


async def record_for_gate(gate: DbWriteGate, fact: NewRecall) -> Recall:
    """Commit deletion evidence in its own write transaction."""
    async with gate.write() as session:
        channel = await channels._ensure_channel(session, fact.channel)
        return await record(session, channel, fact)


async def page(
    gate: DbWriteGate, channel_id: int, *, after: int = 0, limit: int = 100
) -> tuple[Recall, ...]:
    """Read a bounded page using deletion evidence's own durable cursor."""
    queries._bounds(after, limit)
    query = (
        select(MessageRecallRow, ChannelRow)
        .join(ChannelRow)
        .where(MessageRecallRow.channel_id == channel_id, MessageRecallRow.id > after)
        .order_by(MessageRecallRow.id)
        .limit(limit)
    )
    async with gate.read() as session:
        return tuple(value(*row) for row in await session.execute(query))
