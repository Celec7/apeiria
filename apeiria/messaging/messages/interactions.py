"""Persist and query platform interactions as detached message facts."""

import time
from typing import TYPE_CHECKING

from sqlalchemy import or_, select

from apeiria.db.models import ChannelRow, MessageInteractionRow, MessageRow
from apeiria.messaging._parse import (
    INTERACTION_KIND,
    INTERACTION_OPERATION,
    INTERACTION_SOURCE,
)
from apeiria.messaging.types import (
    MAX_PAGE_SIZE,
    Interaction,
    InteractionRef,
    MessageError,
    MessageRef,
)

from . import directory as channels
from . import queries

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from apeiria.db import DbWriteGate
    from apeiria.messaging.types import NewInteraction


def value(
    row: MessageInteractionRow, channel: ChannelRow, target: MessageRow | None
) -> Interaction:
    """Detach an interaction without exposing adapter payloads or ORM rows."""
    return Interaction(
        id=row.id,
        channel_id=channel.id,
        kind=INTERACTION_KIND.validate_python(row.kind),
        actor=row.actor,
        target_user=row.target_user,
        target_message=(
            MessageRef(id=target.id, channel_id=target.channel_id, seq=target.seq)
            if target is not None
            else None
        ),
        target_external_id=row.target_external_id,
        reaction=row.reaction,
        operation=(
            INTERACTION_OPERATION.validate_python(row.operation)
            if row.operation is not None
            else None
        ),
        source=INTERACTION_SOURCE.validate_python(row.source),
        source_identity=row.source_identity,
        occurred_at_ms=row.occurred_at_ms,
        created_at_ms=row.created_at_ms,
    )


async def record(
    session: AsyncSession, channel: ChannelRow, fact: NewInteraction
) -> Interaction:
    """Commit one interaction, deduplicating a source identity when available."""
    row = None
    if fact.source_identity is not None:
        row = await session.scalar(
            select(MessageInteractionRow).where(
                MessageInteractionRow.channel_id == channel.id,
                MessageInteractionRow.source == fact.source,
                MessageInteractionRow.source_identity == fact.source_identity,
            )
        )
    target_id = fact.target_message.id if fact.target_message else None
    if row is not None:
        expected = (
            fact.kind,
            fact.actor,
            fact.target_user,
            target_id,
            fact.target_external_id,
            fact.reaction,
            fact.operation,
            fact.occurred_at_ms,
        )
        actual = (
            row.kind,
            row.actor,
            row.target_user,
            row.target_message_id,
            row.target_external_id,
            row.reaction,
            row.operation,
            row.occurred_at_ms,
        )
        if expected != actual:
            from apeiria.messaging.types import MessageConflictError

            raise MessageConflictError("互动来源标识已用于不同事实")
    else:
        row = MessageInteractionRow(
            channel_id=channel.id,
            kind=fact.kind,
            actor=fact.actor,
            target_user=fact.target_user,
            target_message_id=target_id,
            target_external_id=fact.target_external_id,
            reaction=fact.reaction,
            operation=fact.operation,
            source=fact.source,
            source_identity=fact.source_identity,
            occurred_at_ms=fact.occurred_at_ms,
            created_at_ms=time.time_ns() // 1_000_000,
        )
        session.add(row)
        await session.flush()
    target = (
        await session.get(MessageRow, row.target_message_id)
        if row.target_message_id is not None
        else None
    )
    return value(row, channel, target)


async def record_for_gate(gate: DbWriteGate, fact: NewInteraction) -> Interaction:
    """Resolve one interaction target and commit it in its own write transaction."""
    async with gate.write() as session:
        channel = await channels._ensure_channel(session, fact.channel)
        if fact.target_message is not None:
            target = await session.get(MessageRow, fact.target_message.id)
            if (
                target is None
                or target.channel_id != channel.id
                or target.seq != fact.target_message.seq
                or (
                    fact.target_external_id is not None
                    and target.external_id != fact.target_external_id
                )
            ):
                raise MessageError("互动目标消息不可用或会话不匹配")
        elif fact.target_external_id is not None:
            candidates = tuple(
                await session.scalars(
                    select(MessageRow)
                    .where(
                        MessageRow.channel_id == channel.id,
                        MessageRow.external_id == fact.target_external_id,
                    )
                    .limit(2)
                )
            )
            if len(candidates) == 1:
                target = candidates[0]
                fact = fact.model_copy(
                    update={
                        "target_message": MessageRef(
                            id=target.id,
                            channel_id=target.channel_id,
                            seq=target.seq,
                        )
                    }
                )
        return await record(session, channel, fact)


def _query(channel_id: int):
    """Build the detached interaction projection for one conversation."""
    return (
        select(MessageInteractionRow, ChannelRow, MessageRow)
        .select_from(MessageInteractionRow)
        .join(ChannelRow, MessageInteractionRow.channel_id == ChannelRow.id)
        .outerjoin(MessageRow, MessageInteractionRow.target_message_id == MessageRow.id)
        .where(MessageInteractionRow.channel_id == channel_id)
    )


async def page(
    gate: DbWriteGate, channel_id: int, *, after: int = 0, limit: int = 100
) -> tuple[Interaction, ...]:
    """Read a bounded interaction page using its independent durable cursor."""
    queries._bounds(after, limit)
    query = (
        _query(channel_id)
        .where(MessageInteractionRow.id > after)
        .order_by(MessageInteractionRow.id)
        .limit(limit)
    )
    async with gate.read() as session:
        return tuple(value(*row) for row in await session.execute(query))


async def resolve(gate: DbWriteGate, reference: InteractionRef) -> Interaction:
    """Resolve an exact persisted interaction without exposing its ORM row."""
    query = _query(reference.channel_id).where(MessageInteractionRow.id == reference.id)
    async with gate.read() as session:
        row = (await session.execute(query)).first()
    if row is None:
        raise MessageError("互动引用不存在或不属于指定会话")
    return value(*row)


async def latest_poke(
    gate: DbWriteGate, channel_id: int, *, actor: str, target_user: str
) -> Interaction | None:
    """Read the latest confirmed poke by one actor to one user in a channel."""
    query = (
        _query(channel_id)
        .where(
            MessageInteractionRow.kind == "poke",
            MessageInteractionRow.actor == actor,
            MessageInteractionRow.target_user == target_user,
        )
        .order_by(MessageInteractionRow.id.desc())
        .limit(1)
    )
    async with gate.read() as session:
        row = (await session.execute(query)).first()
    return value(*row) if row is not None else None


async def relevant(
    gate: DbWriteGate,
    channel_id: int,
    *,
    messages: tuple[MessageRef, ...],
    participants: tuple[str, ...],
    limit: int = 16,
) -> tuple[Interaction, ...]:
    """Select bounded interactions attached to current messages or speakers."""
    queries._bounds(0, limit)
    if len(messages) > MAX_PAGE_SIZE or len(participants) > MAX_PAGE_SIZE:
        raise MessageError("互动上下文范围过大")
    if any(reference.channel_id != channel_id for reference in messages):
        raise MessageError("互动上下文引用必须属于当前会话")
    conditions = []
    if messages:
        conditions.append(
            MessageInteractionRow.target_message_id.in_(
                {reference.id for reference in messages}
            )
        )
    identities = tuple(dict.fromkeys(participants))
    if identities:
        conditions.append(
            or_(
                MessageInteractionRow.actor.in_(identities),
                MessageInteractionRow.target_user.in_(identities),
            )
        )
    if not conditions:
        return ()
    query = (
        _query(channel_id)
        .where(or_(*conditions))
        .order_by(MessageInteractionRow.id.desc())
        .limit(limit)
    )
    async with gate.read() as session:
        rows = tuple(value(*row) for row in await session.execute(query))
    return tuple(reversed(rows))
