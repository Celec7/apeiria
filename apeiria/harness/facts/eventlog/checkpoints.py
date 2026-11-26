"""Select expired prefixes and persist replay roots with projection cleanup."""

from typing import TYPE_CHECKING

from sqlalchemy import delete, select

from apeiria.db.models import (
    AIEventCheckpointRow,
    AIEventRow,
    AIInputRow,
    AIInteractionInputRow,
    AIRunRow,
)
from apeiria.harness.facts.eventlog.codec import decode
from apeiria.harness.facts.eventlog.replay import _Replay
from apeiria.harness.facts.retention import RUN_OBSERVATION_WINDOW_MS
from apeiria.harness.types import (
    AIEvent,
    AttentionStarted,
    EventCheckpoint,
    HarnessError,
    InputAccepted,
    InputsAssessed,
    InputsInvalidated,
    InteractionAccepted,
    JudgmentObserved,
    JudgmentRequested,
    RunStarted,
    WatchdogRequested,
)
from apeiria.messaging import InteractionRef, MessageRef

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _source_retention(
    state: _Replay,
    inputs: tuple[MessageRef, ...],
    interactions: tuple[InteractionRef, ...],
) -> int | None:
    """Return a settled source batch's retention age from its durable owner."""
    ages: list[int] = []
    for reference in inputs:
        value = state.inputs.get(reference.id)
        retention = state.input_retention_at_ms.get(reference.id)
        if value is None or value.status != "settled" or retention is None:
            return None
        ages.append(retention)
    for reference in interactions:
        value = state.interaction_inputs.get(reference.id)
        retention = state.interaction_retention_at_ms.get(reference.id)
        if value is None or value.status != "settled" or retention is None:
            return None
        ages.append(retention)
    return max(ages, default=None)


def _retention_at(event: AIEvent, state: _Replay) -> int | None:  # noqa: PLR0911 - typed event variants have distinct retention owners.
    """Resolve the retention clock for one fact from its durable terminal owner."""
    fact = event.fact
    run_id = getattr(fact, "run_id", None)
    if run_id is not None:
        run = state.runs.get(run_id)
        if run is None or run.status == "running":
            return None
        return run.retention_at_ms
    if isinstance(fact, InputAccepted):
        value = state.inputs.get(fact.reference.id)
        return (
            state.input_retention_at_ms.get(fact.reference.id)
            if value is not None and value.status == "settled"
            else None
        )
    if isinstance(fact, InteractionAccepted):
        value = state.interaction_inputs.get(fact.reference.id)
        return (
            state.interaction_retention_at_ms.get(fact.reference.id)
            if value is not None and value.status == "settled"
            else None
        )
    if isinstance(fact, AttentionStarted):
        opportunity = state.opportunities.get(fact.assessment_id)
        if opportunity is None or opportunity.outcome == "checking":
            return None
        source_age = _source_retention(state, fact.inputs, fact.interactions)
        return source_age if source_age is not None else opportunity.retention_at_ms
    if isinstance(fact, (InputsAssessed, InputsInvalidated)):
        return _source_retention(state, fact.inputs, fact.interactions)
    if isinstance(fact, (JudgmentRequested, JudgmentObserved)):
        opportunity = state.opportunities.get(fact.assessment_id)
        if opportunity is None or opportunity.outcome == "checking":
            return None
        source_age = _source_retention(
            state,
            opportunity.started.inputs,
            opportunity.started.interactions,
        )
        return source_age if source_age is not None else opportunity.retention_at_ms
    return event.created_at_ms


async def _checkpoint_tail(
    session: AsyncSession,
    channel_id: int,
    checkpoint: EventCheckpoint | None,
) -> list[AIEventRow]:
    """Read the ordered suffix after the validated per-channel replay root."""
    return list(
        await session.scalars(
            select(AIEventRow)
            .where(
                AIEventRow.channel_id == channel_id,
                AIEventRow.seq > (checkpoint.through_seq if checkpoint else 0),
            )
            .order_by(AIEventRow.seq)
        )
    )


def _replay_tail(
    channel_id: int,
    checkpoint: EventCheckpoint | None,
    rows: list[AIEventRow],
) -> _Replay:
    """Validate a complete suffix before considering any event for deletion."""
    state = _Replay.from_checkpoint(checkpoint) if checkpoint else _Replay(channel_id)
    after = checkpoint.through_seq if checkpoint else 0
    for row in rows:
        if row.seq != after + 1:
            reason = "AI 事件回放遇到序列缺口，不能建立检查点"
            raise HarnessError(reason)
        state.apply(decode(row))
        after = row.seq
    return state


def _prefix_blocker(
    state: _Replay, events: list[AIEvent], *, through_seq: int
) -> int | None:
    """Find the first trigger or execution inside the candidate that blocks a root."""
    blockers = [
        value.accepted_seq
        for value in (*state.inputs.values(), *state.interaction_inputs.values())
        if value.status != "settled"
    ]
    for event in events:
        if event.seq > through_seq:
            continue
        fact = event.fact
        if (
            state.active is not None
            and isinstance(fact, RunStarted)
            and fact.run_id == state.active
        ):
            blockers.append(event.seq)
        if (
            state.attending is not None
            and isinstance(fact, AttentionStarted)
            and fact.assessment_id == state.attending
        ):
            blockers.append(event.seq)
        if (
            isinstance(fact, WatchdogRequested)
            and fact.assessment_id not in state.watchdog_observations
        ):
            blockers.append(event.seq)
    return min(blockers) if blockers else None


def _replay_prefix(
    channel_id: int,
    checkpoint: EventCheckpoint | None,
    rows: list[AIEventRow],
    events: list[AIEvent],
    through_seq: int,
) -> _Replay:
    """Rebuild one candidate prefix without applying its remaining suffix."""
    state = _Replay.from_checkpoint(checkpoint) if checkpoint else _Replay(channel_id)
    for row, event in zip(rows, events, strict=True):
        if row.seq > through_seq:
            break
        state.apply(event)
    return state


def _expired_prefix(
    channel_id: int,
    checkpoint: EventCheckpoint | None,
    rows: list[AIEventRow],
    final: _Replay,
    now_ms: int,
) -> tuple[_Replay, int] | None:
    """Select the largest expired prefix that contains no unresolved state."""
    base_seq = checkpoint.through_seq if checkpoint else 0
    events = [decode(row) for row in rows]
    prefix = _Replay.from_checkpoint(checkpoint) if checkpoint else _Replay(channel_id)
    through_seq = base_seq
    for row, event in zip(rows, events, strict=True):
        if row.seq != through_seq + 1:
            reason = "AI 事件压缩遇到缺口，已停止删除"
            raise HarnessError(reason)
        retention_at_ms = _retention_at(event, final)
        if (
            retention_at_ms is None
            or retention_at_ms + RUN_OBSERVATION_WINDOW_MS > now_ms
        ):
            break
        prefix.apply(event)
        through_seq = row.seq
    if through_seq == base_seq:
        return None
    while True:
        blocker = _prefix_blocker(prefix, events, through_seq=through_seq)
        if blocker is None:
            return prefix, through_seq
        if blocker > through_seq:
            return None
        through_seq = min(through_seq, blocker - 1)
        if through_seq <= base_seq:
            return None
        prefix = _replay_prefix(channel_id, checkpoint, rows, events, through_seq)


async def _save_checkpoint(
    session: AsyncSession,
    prefix: _Replay,
    through_seq: int,
    now_ms: int,
    row: AIEventCheckpointRow | None,
) -> None:
    """Persist the replay root in the same transaction as projection cleanup."""
    root = prefix.checkpoint(through_seq)
    payload = root.model_dump(
        mode="json",
        exclude={"version", "channel_id", "through_seq", "through_event_id"},
    )
    if row is None:
        session.add(
            AIEventCheckpointRow(
                channel_id=root.channel_id,
                through_seq=root.through_seq,
                through_event_id=root.through_event_id,
                version=root.version,
                payload=payload,
                created_at_ms=now_ms,
            )
        )
        return
    row.through_seq = root.through_seq
    row.through_event_id = root.through_event_id
    row.version = root.version
    row.payload = payload
    row.created_at_ms = now_ms


async def _purge_compacted_projections(
    session: AsyncSession,
    channel_id: int,
    through_seq: int,
    prefix: _Replay,
    now_ms: int,
) -> None:
    """Remove settled identity projections whose source facts are in the root."""
    await session.execute(
        delete(AIInputRow).where(
            AIInputRow.channel_id == channel_id,
            AIInputRow.accepted_seq <= through_seq,
            AIInputRow.status == "settled",
        )
    )
    await session.execute(
        delete(AIInteractionInputRow).where(
            AIInteractionInputRow.channel_id == channel_id,
            AIInteractionInputRow.accepted_seq <= through_seq,
            AIInteractionInputRow.status == "settled",
        )
    )
    expired_runs = tuple(
        run.id
        for run in prefix.runs.values()
        if run.status != "running"
        and run.retention_at_ms is not None
        and run.retention_at_ms + RUN_OBSERVATION_WINDOW_MS <= now_ms
    )
    if expired_runs:
        await session.execute(delete(AIRunRow).where(AIRunRow.id.in_(expired_runs)))
