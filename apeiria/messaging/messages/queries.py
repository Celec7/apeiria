"""Read detached message projections without opening write transactions."""

import time
from typing import Literal

from sqlalchemy import func, select

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    ChannelRow,
    MessageObservationRow,
    MessageRecallRow,
    MessageRow,
)
from apeiria.messaging._parse import CHANNEL_KIND, DIRECTION, SENDER_KIND
from apeiria.messaging.types import (
    MAX_CURSOR,
    MAX_PAGE_SIZE,
    Channel,
    ChannelKey,
    HistoryStorage,
    Message,
    MessageError,
    MessageRef,
    Observation,
)


async def storage(gate: DbWriteGate) -> HistoryStorage:
    """Count uncleared content as database data without duplicating file totals."""
    async with gate.read() as session:
        count, oldest = (
            await session.execute(
                select(
                    func.count(MessageRow.id), func.min(MessageRow.created_at_ms)
                ).where(MessageRow.cleared.is_(False))
            )
        ).one()
    return HistoryStorage(
        observed_at_ms=time.time_ns() // 1_000_000,
        messages=count,
        oldest_at_ms=oldest,
    )


async def observations(gate: DbWriteGate, message_id: int) -> tuple[Observation, ...]:
    """Read raw observations explicitly without including them in history or SSE."""
    async with gate.read() as session:
        rows = await session.scalars(
            select(MessageObservationRow)
            .where(MessageObservationRow.message_id == message_id)
            .order_by(MessageObservationRow.kind)
        )
        return tuple(Observation.model_validate(row.value) for row in rows)


async def resolve(gate: DbWriteGate, reference: MessageRef) -> Message:
    """Read a current persisted value after checking its complete identity.

    Missing, mismatched, cleared or recalled references fail explicitly.
    Possession of a reference does not grant consumer-specific permissions.
    """
    message = await get(gate, reference.id)
    if message is None or message.ref != reference:
        reason = "消息引用不存在或会话、序号不匹配"
        raise MessageError(reason)
    if message.cleared or message.recalled:
        reason = "所引用的消息已被清理或撤回"
        raise MessageError(reason)
    return message


async def inspect(gate: DbWriteGate, reference: MessageRef) -> Message:
    """Read an exact persisted reference with its current recall/cleanup flags.

    Unlike ``resolve``, this inspection retains invalidation metadata so callers
    can report why content is unavailable. Consumers must not treat the returned
    value as eligible model input and must redact content when invalidated.
    """
    message = await get(gate, reference.id)
    if message is None or message.ref != reference:
        reason = "消息引用不存在或会话、序号不匹配"
        raise MessageError(reason)
    return message


async def get(gate: DbWriteGate, message_id: int) -> Message | None:
    """Read one persisted message and its stable conversation identity."""
    query = (
        select(MessageRow, ChannelRow)
        .join(ChannelRow)
        .where(MessageRow.id == message_id)
    )
    async with gate.read() as session:
        result = (await session.execute(query)).one_or_none()
        return _message(*result) if result is not None else None


async def lookup(
    gate: DbWriteGate, channel_id: int, ids: tuple[int, ...]
) -> tuple[Message, ...]:
    """Read a bounded set of message identities within one conversation."""
    if (
        not 1 <= channel_id <= MAX_CURSOR
        or len(ids) > MAX_PAGE_SIZE
        or any(not 1 <= identity <= MAX_CURSOR for identity in ids)
    ):
        raise MessageError("消息查询参数无效")
    if not ids:
        return ()
    query = (
        select(MessageRow, ChannelRow)
        .join(ChannelRow)
        .where(MessageRow.channel_id == channel_id, MessageRow.id.in_(ids))
        .order_by(MessageRow.id)
    )
    async with gate.read() as session:
        return tuple(_message(*row) for row in await session.execute(query))


async def find(
    gate: DbWriteGate,
    channel: ChannelKey,
    *,
    direction: Literal["in", "out"],
    external_id: str,
) -> Message | None:
    """Find an external message identity without creating a conversation."""
    query = (
        select(MessageRow, ChannelRow)
        .join(ChannelRow)
        .where(
            ChannelRow.platform == channel.platform,
            ChannelRow.bot == channel.bot,
            ChannelRow.kind == channel.kind,
            ChannelRow.target == channel.target,
            ChannelRow.parent == channel.parent,
            MessageRow.direction == direction,
            MessageRow.external_id == external_id,
        )
    )
    async with gate.read() as session:
        result = (await session.execute(query)).one_or_none()
        return _message(*result) if result is not None else None


async def locate(
    gate: DbWriteGate,
    platform: str,
    bot: str,
    external_id: str,
    *,
    target: str | None = None,
) -> tuple[ChannelKey, ...]:
    """Read known scopes for a protocol-addressed message without guessing one.

    Callers must establish the native ID's uniqueness scope before using this
    query for evidence. A single local match alone does not prove uniqueness.
    """
    query = (
        select(ChannelRow)
        .join(MessageRow)
        .where(
            ChannelRow.platform == platform,
            ChannelRow.bot == bot,
            MessageRow.external_id == external_id,
        )
    )
    if target is not None:
        query = query.where(ChannelRow.target == target)
    async with gate.read() as session:
        rows = tuple(
            await session.scalars(
                query.distinct().order_by(ChannelRow.id).limit(MAX_PAGE_SIZE + 1)
            )
        )
        if len(rows) > MAX_PAGE_SIZE:
            raise MessageError("消息原生标识匹配过多会话，无法可靠定位")
        return tuple(
            ChannelKey(**_channel(row).model_dump(exclude={"id", "last_seq"}))
            for row in rows
        )


async def cursor(gate: DbWriteGate) -> int:
    """Return the largest committed global message identity, or zero."""
    async with gate.read() as session:
        return (await session.scalar(select(func.max(MessageRow.id)))) or 0


async def recall_cursor(gate: DbWriteGate) -> int:
    """Return the current evidence cursor independently of message identities."""
    async with gate.read() as session:
        return (await session.scalar(select(func.max(MessageRecallRow.id)))) or 0


def _channel(row: ChannelRow) -> Channel:
    """Copy ORM attributes into an immutable conversation value."""
    return Channel(
        id=row.id,
        platform=row.platform,
        bot=row.bot,
        kind=CHANNEL_KIND.validate_python(row.kind),
        target=row.target,
        parent=row.parent,
        last_seq=row.next_seq - 1,
    )


def _message(row: MessageRow, channel: ChannelRow) -> Message:
    """Copy a message and its channel identity without retaining ORM objects."""
    return Message(
        id=row.id,
        channel_id=row.channel_id,
        seq=row.seq,
        channel=ChannelKey(**_channel(channel).model_dump(exclude={"id", "last_seq"})),
        direction=DIRECTION.validate_python(row.direction),
        sender=row.sender,
        sender_kind=SENDER_KIND.validate_python(row.sender_kind),
        sender_bot_confirmed=row.sender_bot_confirmed,
        sender_name=row.sender_name,
        sender_nickname=row.sender_nickname,
        sender_avatar=row.sender_avatar,
        platform_role=row.platform_role,
        sender_title=row.sender_title,
        recipient=row.recipient,
        origin=row.origin,
        caused_by=row.caused_by,
        sent_at_ms=row.sent_at_ms,
        reply_to=row.reply_to,
        text=row.text,
        segments=row.segments,
        external_id=row.external_id,
        created_at_ms=row.created_at_ms,
        cleared=row.cleared,
        recalled=row.recalled,
    )


def _bounds(after: int, limit: int) -> None:
    """Keep cursors nonnegative and query pages bounded."""
    if not 0 <= after <= MAX_CURSOR or not 1 <= limit <= MAX_PAGE_SIZE:
        reason = "消息游标或分页大小无效"
        raise MessageError(reason)
