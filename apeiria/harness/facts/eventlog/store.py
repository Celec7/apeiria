"""Append versioned Harness facts and validate ordered reads inside their owner."""

import time
from typing import TYPE_CHECKING

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from apeiria.db.models import (
    AIEventCheckpointRow,
    AIEventRow,
    AIRunRow,
)
from apeiria.harness.facts.eventlog.checkpoints import _checkpoint_tail, _replay_tail
from apeiria.harness.facts.eventlog.codec import decode
from apeiria.harness.facts.retention import RUN_OBSERVATION_WINDOW_MS
from apeiria.harness.types import (
    AIEvent,
    AttentionStarted,
    DeliveryObserved,
    EventCheckpoint,
    Fact,
    HarnessError,
    Opportunity,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _checkpoint(row: AIEventCheckpointRow) -> EventCheckpoint:
    """Validate the persisted replay root before using it to skip old facts."""
    try:
        value = EventCheckpoint.model_validate(
            {
                **row.payload,
                "version": row.version,
                "channel_id": row.channel_id,
                "through_seq": row.through_seq,
                "through_event_id": row.through_event_id,
            }
        )
    except ValidationError as exc:
        reason = "AI 检查点损坏或版本不受支持，已停止回放"
        raise HarnessError(reason) from exc
    if value.channel_id != row.channel_id:
        reason = "AI 检查点索引与会话不一致"
        raise HarnessError(reason)
    return value


async def append(
    session: AsyncSession,
    channel_id: int,
    key: str,
    fact: Fact,
    *,
    created_at_ms: int | None = None,
) -> AIEvent:
    """Append within an owner's transaction, accepting only exact idempotent repeats.

    This internal writer accepts a session only from the Harness persistence owner;
    it is not an exported cross-capability API.
    """
    payload = fact.model_dump(mode="json")
    existing = await session.scalar(
        select(AIEventRow).where(
            AIEventRow.channel_id == channel_id, AIEventRow.key == key
        )
    )
    if existing is not None:
        if existing.version != 1 or existing.payload != payload:
            message = "AI 事件幂等标识对应的事实不一致"
            raise HarnessError(message)
        return decode(existing)
    if isinstance(fact, DeliveryObserved):
        run = await session.get(AIRunRow, fact.run_id)
        if run is None:
            raise HarnessError("投递观察缺少保留期内的执行记录")
        if (
            run.status != "running"
            and run.retention_at_ms is not None
            and run.retention_at_ms + RUN_OBSERVATION_WINDOW_MS
            <= time.time_ns() // 1_000_000
        ):
            raise HarnessError("执行观测期限已结束，不能再追加投递事实")
    last_seq = (
        await session.scalar(
            select(func.max(AIEventRow.seq)).where(AIEventRow.channel_id == channel_id)
        )
        or 0
    )
    checkpoint = await session.get(AIEventCheckpointRow, channel_id)
    seq = max(last_seq, checkpoint.through_seq if checkpoint is not None else 0) + 1
    row = AIEventRow(
        channel_id=channel_id,
        seq=seq,
        key=key,
        version=1,
        payload=payload,
        created_at_ms=created_at_ms
        if created_at_ms is not None
        else time.time_ns() // 1_000_000,
        run_id=getattr(fact, "run_id", None),
    )
    session.add(row)
    await session.flush()
    return decode(row)


async def active_attention(
    session: AsyncSession, channel_id: int
) -> Opportunity | None:
    """Read an unresolved attention fact without a process-local reservation."""
    resolved = aliased(AIEventRow)
    closed = (
        select(resolved.id)
        .where(
            resolved.channel_id == AIEventRow.channel_id,
            resolved.payload["kind"].as_string() == "inputs.assessed",
            resolved.payload["assessment_id"].as_string()
            == AIEventRow.payload["assessment_id"].as_string(),
        )
        .correlate(AIEventRow)
        .exists()
    )
    rows = list(
        await session.scalars(
            select(AIEventRow)
            .where(
                AIEventRow.channel_id == channel_id,
                AIEventRow.payload["kind"].as_string() == "attention.started",
                ~closed,
            )
            .order_by(AIEventRow.seq)
            .limit(2)
        )
    )
    if len(rows) > 1:
        reason = "会话存在多个未结算关注机会，已停止调度"
        raise HarnessError(reason)
    if not rows:
        return None
    event = decode(rows[0])
    if not isinstance(event.fact, AttentionStarted):
        raise HarnessError("关注机会索引与事实不一致")
    return Opportunity(
        channel_id=event.channel_id,
        started=event.fact,
        started_at_ms=event.created_at_ms,
    )


async def validate_run(session: AsyncSession, run_id: str) -> None:
    """Validate the owning channel so continuation facts can reference prior Runs."""
    run = await session.get(AIRunRow, run_id)
    if run is None:
        raise HarnessError("AI 执行不存在")  # noqa: TRY003
    stored = await session.get(AIEventCheckpointRow, run.channel_id)
    checkpoint = _checkpoint(stored) if stored is not None else None
    rows = await _checkpoint_tail(session, run.channel_id, checkpoint)
    if not rows:
        reason = "AI 执行没有开始事实"
        raise HarnessError(reason)
    state = _replay_tail(run.channel_id, checkpoint, rows)
    if run_id not in state.runs:
        raise HarnessError("AI 执行认领事实无法验证")  # noqa: TRY003
