"""Expose bounded typed event reads and replay without owning writes."""

import time

from sqlalchemy import delete, func, select

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    AIEventCheckpointRow,
    AIEventRow,
)
from apeiria.harness.facts.eventlog.checkpoints import (
    _checkpoint_tail,
    _expired_prefix,
    _purge_compacted_projections,
    _replay_tail,
    _save_checkpoint,
)
from apeiria.harness.facts.eventlog.codec import decode
from apeiria.harness.facts.eventlog.replay import _Replay
from apeiria.harness.facts.eventlog.store import _checkpoint
from apeiria.harness.types import (
    PAGE_LIMIT,
    AIEvent,
    ChannelState,
    HarnessError,
)


class Events:
    """Expose bounded typed reads while keeping writes in state transitions."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind existing persistence without a queue, client or background task."""
        self._gate = gate

    async def read(
        self, channel_id: int, *, after: int = 0, limit: int = 100
    ) -> tuple[AIEvent, ...]:
        """Read a contiguous page, rejecting unsupported schema or missing facts."""
        if channel_id < 1 or after < 0 or not 1 <= limit <= PAGE_LIMIT:
            message = "AI 事件查询范围无效"
            raise HarnessError(message)
        async with self._gate.read() as session:
            checkpoint = await session.get(AIEventCheckpointRow, channel_id)
            if checkpoint is not None and after < checkpoint.through_seq:
                reason = "所请求的 AI 事件前缀已压缩，请从检查点游标继续"
                raise HarnessError(reason)
            rows = list(
                await session.scalars(
                    select(AIEventRow)
                    .where(AIEventRow.channel_id == channel_id, AIEventRow.seq > after)
                    .order_by(AIEventRow.seq)
                    .limit(limit)
                )
            )
            values = tuple(decode(row) for row in rows)
        if any(event.seq != after + index + 1 for index, event in enumerate(values)):
            message = "AI 事件序列存在缺口，不能跳过事实继续处理"
            raise HarnessError(message)
        return values

    async def replay(self, channel_id: int) -> ChannelState:
        """Rebuild a finite captured prefix without redoing any external action."""
        if channel_id < 1:
            reason = "AI 事件回放需要有效会话标识"
            raise HarnessError(reason)
        async with self._gate.read() as session:
            row = await session.get(AIEventCheckpointRow, channel_id)
            checkpoint = _checkpoint(row) if row is not None else None
            last = (
                await session.scalar(
                    select(func.max(AIEventRow.seq)).where(
                        AIEventRow.channel_id == channel_id
                    )
                )
                or 0
            )
        if checkpoint is not None:
            last = max(last, checkpoint.through_seq)
            state = _Replay.from_checkpoint(checkpoint)
            after = checkpoint.through_seq
        else:
            state = _Replay(channel_id)
            after = 0
        while after < last:
            events = await self.read(
                channel_id, after=after, limit=min(PAGE_LIMIT, last - after)
            )
            if not events:
                reason = "AI 事件在回放期间缺失，不能推进恢复"
                raise HarnessError(reason)
            for event in events:
                state.apply(event)
            after = events[-1].seq
        return ChannelState(
            channel_id=channel_id,
            last_seq=last,
            inputs=tuple(state.inputs.values()),
            interaction_inputs=tuple(state.interaction_inputs.values()),
            runs=tuple(state.runs.values()),
            context=state.context if state.context.revision else None,
            stopped_before_seq=state.stopped_before_seq,
            opportunities=tuple(state.opportunities.values()),
            attention=state.attention if state.attention.revision else None,
        )

    async def compact(self, channel_id: int, *, now_ms: int | None = None) -> int:
        """Checkpoint and release only a contiguous prefix past its retention window."""
        if channel_id < 1:
            reason = "AI 事件压缩需要有效会话标识"
            raise HarnessError(reason)
        now = now_ms if now_ms is not None else time.time_ns() // 1_000_000
        async with self._gate.write() as session:
            stored = await session.get(AIEventCheckpointRow, channel_id)
            checkpoint = _checkpoint(stored) if stored is not None else None
            rows = await _checkpoint_tail(session, channel_id, checkpoint)
            if not rows:
                return 0
            final = _replay_tail(channel_id, checkpoint, rows)
            if final.active is not None or final.attending is not None:
                reason = "恢复尚未结算活动执行，不能压缩 AI 事件"
                raise HarnessError(reason)
            if any(
                task_id not in final.tool_task_results for task_id in final.tool_tasks
            ):
                return 0
            safe = _expired_prefix(channel_id, checkpoint, rows, final, now)
            if safe is None:
                return 0
            prefix, through_seq = safe
            await _save_checkpoint(session, prefix, through_seq, now, stored)
            await _purge_compacted_projections(
                session, channel_id, through_seq, prefix, now
            )
            await session.execute(
                delete(AIEventRow).where(
                    AIEventRow.channel_id == channel_id,
                    AIEventRow.seq <= through_seq,
                )
            )
            return through_seq - (checkpoint.through_seq if checkpoint else 0)

    async def for_run(
        self, run_id: str, *, after: int = 0, limit: int = 100
    ) -> tuple[AIEvent, ...]:
        """Read one run's facts by global cursor without scanning channel history."""
        if after < 0 or not 1 <= limit <= PAGE_LIMIT:
            reason = "AI 执行事件查询范围无效"
            raise HarnessError(reason)
        async with self._gate.read() as session:
            rows = await session.scalars(
                select(AIEventRow)
                .where(
                    AIEventRow.run_id == run_id,
                    AIEventRow.id > after,
                )
                .order_by(AIEventRow.id)
                .limit(limit)
            )
            return tuple(decode(row) for row in rows)
