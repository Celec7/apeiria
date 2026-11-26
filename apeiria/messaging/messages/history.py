"""Read bounded chronological history and linked output responses."""

from sqlalchemy import select

from apeiria.db import DbWriteGate
from apeiria.db.models import ChannelRow, MessageRow
from apeiria.messaging.types import MAX_PAGE_SIZE, Message, MessageError, MessageRef

from . import queries


async def history(
    gate: DbWriteGate,
    channel_id: int | None = None,
    *,
    after: int | None = None,
    before: int | None = None,
    limit: int = 100,
    query: str | None = None,
    origin_ref: str | None = None,
) -> tuple[Message, ...]:
    """Read chronological history, optionally continuing after a global cursor.

    Without a cursor the most recent page is returned. An explicit cursor,
    including zero, reads forward for lossless replay. Search treats SQL
    wildcard characters as literal text.
    ``origin_ref`` selects an exact producer association, never a text match.
    """
    queries._bounds(after or 0, limit)
    if origin_ref is not None and not 1 <= len(origin_ref) <= 512:  # noqa: PLR2004
        reason = "消息来源关联标识无效"
        raise MessageError(reason)
    if before is not None:
        queries._bounds(before, limit)
        if after is not None:
            reason = "消息查询不能同时指定前后游标"
            raise MessageError(reason)
    statement = (
        select(MessageRow, ChannelRow)
        .join(ChannelRow)
        .where(MessageRow.cleared.is_(False))
    )
    if channel_id is not None:
        statement = statement.where(MessageRow.channel_id == channel_id)
    if after is not None:
        statement = statement.where(MessageRow.id > after).order_by(MessageRow.id)
    else:
        statement = statement.order_by(MessageRow.id.desc())
        if before is not None:
            statement = statement.where(MessageRow.id < before)
    if query is not None:
        statement = statement.where(MessageRow.text.contains(query, autoescape=True))
    if origin_ref is not None:
        statement = statement.where(MessageRow.origin["ref"].as_string() == origin_ref)
    async with gate.read() as session:
        rows = (await session.execute(statement.limit(limit))).all()
        values = tuple(queries._message(*row) for row in rows)
    return values if after is not None else tuple(reversed(values))


async def responses(
    gate: DbWriteGate,
    references: tuple[MessageRef, ...],
    *,
    after: int = 0,
    limit: int = 100,
) -> tuple[Message, ...]:
    """Read confirmed same-channel output linked to exact valid sources."""
    queries._bounds(after, limit)
    if (
        not references
        or len(references) > MAX_PAGE_SIZE
        or (
            len(set(references)) != len(references)
            or len({reference.channel_id for reference in references}) != 1
        )
    ):
        raise MessageError("回复关联查询需要同一会话的有限、不重复来源")
    for reference in references:
        await queries.resolve(gate, reference)
    channel_id = references[0].channel_id
    async with gate.read() as session:
        rows = await session.execute(
            select(MessageRow, ChannelRow)
            .join(ChannelRow)
            .where(
                MessageRow.channel_id == channel_id,
                MessageRow.id > after,
                MessageRow.direction == "out",
                MessageRow.cleared.is_(False),
                MessageRow.caused_by["id"]
                .as_integer()
                .in_([reference.id for reference in references]),
            )
            .order_by(MessageRow.id)
            .limit(limit)
        )
        values = tuple(queries._message(*row) for row in rows)
    if any(value.caused_by not in references for value in values):
        raise MessageError("回复关联的持久来源引用不一致")
    return values
