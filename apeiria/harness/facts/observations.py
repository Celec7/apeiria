"""Reduce terminal Harness facts into bounded observations and daily metrics."""

import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import Field, model_validator
from sqlalchemy import and_, delete, func, or_, select, true

from apeiria.db.models import (
    AIContentRow,
    AIContentUseRow,
    AIEventRow,
    AIObservationDailyRow,
    AIRunObservationRow,
)
from apeiria.harness.facts.eventlog import decode
from apeiria.harness.facts.materials import _purge_expired as _purge_expired_materials
from apeiria.harness.facts.retention import RUN_OBSERVATION_WINDOW_MS
from apeiria.harness.types import (
    DeliveryObserved,
    HarnessError,
    Run,
    RunEnded,
    RunStarted,
    StepFailed,
    StepFinished,
    StepStarted,
    ToolFinished,
    ToolStarted,
    Value,
)
from apeiria.messaging import MAX_PAGE_SIZE, InteractionRef, MessageRef

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from apeiria.db import DbWriteGate


MAX_RUN_PAGE = 100
MAX_DAILY_PAGE = 5000
type Trigger = Literal["message", "interaction", "scheduled", "mixed"]
type ObservationMode = Literal["session", "heuristic"]
type Dimension = Literal["run", "model", "tool", "delivery"]
type StepResult = StepFinished | StepFailed
type Metric = tuple[str, str, str, int, int]


class StepObservation(Value):
    """Describe one model step without retaining request or response content."""

    step_id: str
    model: str | None = None
    call_id: str | None = None
    status: Literal["running", "finished", "failed"]
    finish: str | None = None
    code: str | None = None
    started_at_ms: int
    ended_at_ms: int | None = None
    tools: tuple[str, ...] = ()


class ToolObservation(Value):
    """Describe one tool outcome without arguments or result material."""

    owner: str
    name: str
    status: Literal[
        "running",
        "success",
        "not_executed",
        "failed",
        "unknown",
        "cancelled",
    ]
    started_at_ms: int | None = None
    ended_at_ms: int | None = None


class DeliveryObservation(Value):
    """Describe delivery settlement without duplicating message content."""

    status: Literal["sent", "failed", "unknown"]
    code: str | None = None


class RunObservation(Value):
    """Expose a content-free run summary during its bounded window."""

    run_id: str
    channel_id: int
    mode: ObservationMode
    trigger: Trigger
    outcome: str
    started_at_ms: int
    ended_at_ms: int
    duration_ms: int = Field(ge=0)
    retention_at_ms: int
    error_code: str | None = None
    error_message: str | None = None
    inputs: tuple[MessageRef, ...] = ()
    interactions: tuple[InteractionRef, ...] = ()
    task_sources: tuple[MessageRef, ...] = ()
    steps: tuple[StepObservation, ...] = ()
    tools: tuple[ToolObservation, ...] = ()
    deliveries: tuple[DeliveryObservation, ...] = ()


class ReplyFailure(Value):
    """Refer to a terminal failed run from its exact input message."""

    message_id: int
    run_id: str


class DailyObservation(Value):
    """Return identity-free daily counters by mode, trigger and result."""

    day: str
    mode: Literal["session", "heuristic"]
    trigger: Trigger
    dimension: Dimension
    value: str
    result: str
    count: int = Field(ge=0)
    duration_ms: int = Field(ge=0)


class DailyObservationFilters(Value):
    """Bound the dimensions and date range for one aggregate query."""

    from_day: date | None = None
    to_day: date | None = None
    mode: ObservationMode | None = None
    trigger: Trigger | None = None
    dimension: Dimension | None = None
    value: str | None = Field(default=None, max_length=256)
    limit: int = Field(default=500, ge=1, le=MAX_DAILY_PAGE)

    @model_validator(mode="after")
    def date_range(self) -> DailyObservationFilters:
        """Reject a reversed range before querying the owner projection."""
        if (
            self.from_day is not None
            and self.to_day is not None
            and self.from_day > self.to_day
        ):
            raise ValueError("观测起始日不能晚于结束日")
        return self


class Observations:
    """Read bounded run summaries and identity-free daily aggregates."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind the Harness persistence gate without starting background work."""
        self._gate = gate

    async def get(self, run_id: str) -> RunObservation | None:
        """Read one exact summary only while its 14-day window remains open."""
        if re.fullmatch(r"[0-9a-f]{32}", run_id) is None:
            reason = "Run 观测标识无效"
            raise HarnessError(reason)
        now = time.time_ns() // 1_000_000
        async with self._gate.read() as session:
            row = await session.get(AIRunObservationRow, run_id)
            if row is None or row.expires_at_ms <= now:
                return None
            return RunObservation.model_validate(row.value)

    async def runs(
        self,
        *,
        channel_id: int | None = None,
        before: tuple[int, str] | None = None,
        limit: int = 50,
    ) -> tuple[RunObservation, ...]:
        """Read a finite page of unexpired summaries in stable reverse order."""
        if (
            limit < 1
            or limit > MAX_RUN_PAGE
            or (channel_id is not None and channel_id < 1)
        ):
            reason = "Run 观测查询范围无效"
            raise HarnessError(reason)
        now = time.time_ns() // 1_000_000
        async with self._gate.read() as session:
            query = select(AIRunObservationRow).where(
                AIRunObservationRow.expires_at_ms > now
            )
            if channel_id is not None:
                query = query.where(AIRunObservationRow.channel_id == channel_id)
            if before is not None:
                retention_at_ms, run_id = before
                query = query.where(
                    or_(
                        AIRunObservationRow.retention_at_ms < retention_at_ms,
                        and_(
                            AIRunObservationRow.retention_at_ms == retention_at_ms,
                            AIRunObservationRow.run_id < run_id,
                        ),
                    )
                )
            rows = await session.scalars(
                query.order_by(
                    AIRunObservationRow.retention_at_ms.desc(),
                    AIRunObservationRow.run_id.desc(),
                ).limit(limit)
            )
            return tuple(RunObservation.model_validate(row.value) for row in rows)

    async def reply_failures(
        self, channel_id: int, message_ids: tuple[int, ...]
    ) -> tuple[ReplyFailure, ...]:
        """Read the latest retained outcome per requested input in this channel."""
        if not message_ids:
            return ()
        if len(message_ids) > MAX_PAGE_SIZE or channel_id < 1:
            reason = "回复观测查询范围无效"
            raise HarnessError(reason)
        row = AIRunObservationRow
        inputs = func.json_each(row.value, "$.inputs").table_valued("value")
        message_id = func.json_extract(inputs.c.value, "$.id")
        ranked = (
            select(
                message_id.label("message_id"),
                row.run_id,
                func.json_extract(row.value, "$.outcome").label("outcome"),
                func.row_number()
                .over(
                    partition_by=message_id,
                    order_by=(row.retention_at_ms.desc(), row.run_id.desc()),
                )
                .label("rank"),
            )
            .select_from(row)
            .join(inputs, true())
            .where(
                row.channel_id == channel_id,
                row.expires_at_ms > time.time_ns() // 1_000_000,
                message_id.in_(message_ids),
                func.json_extract(inputs.c.value, "$.channel_id") == channel_id,
            )
            .subquery()
        )
        async with self._gate.read() as session:
            rows = await session.execute(
                select(ranked.c.message_id, ranked.c.run_id).where(
                    ranked.c.rank == 1, ranked.c.outcome == "failed"
                )
            )
            return tuple(
                ReplyFailure(message_id=input_id, run_id=run_id)
                for input_id, run_id in rows
            )

    async def daily(
        self, filters: DailyObservationFilters
    ) -> tuple[DailyObservation, ...]:
        """Read a finite, identity-free aggregate page under optional dimensions."""
        async with self._gate.read() as session:
            query = select(AIObservationDailyRow)
            if filters.from_day is not None:
                query = query.where(
                    AIObservationDailyRow.day >= filters.from_day.isoformat()
                )
            if filters.to_day is not None:
                query = query.where(
                    AIObservationDailyRow.day <= filters.to_day.isoformat()
                )
            if filters.mode is not None:
                query = query.where(AIObservationDailyRow.mode == filters.mode)
            if filters.trigger is not None:
                query = query.where(AIObservationDailyRow.trigger == filters.trigger)
            if filters.dimension is not None:
                query = query.where(
                    AIObservationDailyRow.dimension == filters.dimension
                )
            if filters.value is not None:
                query = query.where(AIObservationDailyRow.value == filters.value)
            rows = await session.scalars(
                query.order_by(
                    AIObservationDailyRow.day.desc(),
                    AIObservationDailyRow.dimension,
                    AIObservationDailyRow.value,
                    AIObservationDailyRow.result,
                ).limit(filters.limit)
            )
            return tuple(
                DailyObservation.model_validate(
                    {
                        "day": row.day,
                        "mode": row.mode,
                        "trigger": row.trigger,
                        "dimension": row.dimension,
                        "value": row.value,
                        "result": row.result,
                        "count": row.count,
                        "duration_ms": row.duration_ms,
                    }
                )
                for row in rows
            )

    async def _purge_expired(self) -> None:
        """Apply observation and material deadlines during durable recovery."""
        now = time.time_ns() // 1_000_000
        async with self._gate.write() as session:
            await session.execute(
                delete(AIRunObservationRow).where(
                    AIRunObservationRow.expires_at_ms <= now
                )
            )
            await _purge_expired_materials(session, now)


@dataclass(slots=True)
class _RunEvents:
    """Collect the minimum event metadata needed for a bounded run summary."""

    started: RunStarted | None = None
    ended: RunEnded | None = None
    steps: dict[str, tuple[StepStarted, int]] = field(default_factory=dict)
    step_results: dict[str, tuple[StepResult, int]] = field(default_factory=dict)
    tools: dict[tuple[str, str], tuple[ToolStarted, int]] = field(default_factory=dict)
    tool_results: dict[tuple[str, str], tuple[ToolFinished, int]] = field(
        default_factory=dict
    )
    deliveries: list[DeliveryObserved] = field(default_factory=list)


def _trigger(fact: RunStarted) -> Trigger:
    """Reduce actual initial trigger types without recording their identities."""
    kinds = set()
    if fact.inputs:
        kinds.add("message")
    if fact.interactions:
        kinds.add("interaction")
    if fact.tasks:
        kinds.add("scheduled")
    if kinds == {"message"}:
        return "message"
    if kinds == {"interaction"}:
        return "interaction"
    if kinds == {"scheduled"}:
        return "scheduled"
    return "mixed"


def _model_name(value: object) -> str | None:
    """Read a bounded model identity from request metadata only."""
    if not isinstance(value, dict):
        return None
    model = value.get("model")
    if not isinstance(model, dict):
        return None
    supplier = model.get("supplier")
    name = model.get("model")
    if not isinstance(supplier, str) or not isinstance(name, str):
        return None
    return f"{supplier}:{name}"[:256]


async def _step_model(
    session: AsyncSession, run_id: str, reference: str, now_ms: int
) -> str | None:
    """Resolve only the small, content-free model identity for one request."""
    hold = await session.get(AIContentUseRow, (reference, "run", run_id))
    if hold is None or (
        hold.expires_at_ms is not None and hold.expires_at_ms <= now_ms
    ):
        return None
    row = await session.get(AIContentRow, reference)
    if row is None or row.format != "model.transcript" or row.version != 1:
        return None
    return _model_name(row.value)


async def _collect_events(
    session: AsyncSession, events: tuple[AIEventRow, ...]
) -> tuple[_RunEvents, dict[str, str | None]]:
    """Decode the run's ordered facts and resolve selected model identities."""
    collected = _RunEvents()
    models: dict[str, str | None] = {}
    now_ms = time.time_ns() // 1_000_000
    for row in events:
        fact = decode(row).fact
        if isinstance(fact, RunStarted):
            collected.started = fact
        elif isinstance(fact, RunEnded):
            collected.ended = fact
        elif isinstance(fact, StepStarted):
            collected.steps[fact.step_id] = (fact, row.created_at_ms)
            models[fact.step_id] = await _step_model(
                session, fact.run_id, fact.request_ref, now_ms
            )
        elif isinstance(fact, (StepFinished, StepFailed)):
            collected.step_results[fact.step_id] = (fact, row.created_at_ms)
        elif isinstance(fact, ToolStarted):
            collected.tools[(fact.step_id, fact.call_id)] = (fact, row.created_at_ms)
        elif isinstance(fact, ToolFinished):
            collected.tool_results[(fact.step_id, fact.call_id)] = (
                fact,
                row.created_at_ms,
            )
        elif isinstance(fact, DeliveryObserved):
            collected.deliveries.append(fact)
    return collected, models


def _step_observations(
    collected: _RunEvents, models: dict[str, str | None]
) -> tuple[StepObservation, ...]:
    """Project model steps without request or result content."""
    output = []
    for step_id, (_, started_at_ms) in collected.steps.items():
        result, ended_at_ms = collected.step_results.get(step_id, (None, None))
        names = tuple(
            sorted(
                {
                    item.tool.name
                    for item, _ in collected.tools.values()
                    if item.step_id == step_id
                }
            )
        )
        if isinstance(result, StepFinished):
            status: Literal["running", "finished", "failed"] = "finished"
            finish = result.finish
            code = None
            call_id = result.call_id
        elif isinstance(result, StepFailed):
            status = "failed"
            finish = None
            code = result.code
            call_id = result.call_id
        else:
            status = "running"
            finish = code = call_id = None
        output.append(
            StepObservation(
                step_id=step_id,
                model=models.get(step_id),
                call_id=call_id,
                status=status,
                finish=finish,
                code=code,
                started_at_ms=started_at_ms,
                ended_at_ms=ended_at_ms,
                tools=names,
            )
        )
    return tuple(output)


def _tool_observations(collected: _RunEvents) -> tuple[ToolObservation, ...]:
    """Project tool outcomes and durations without arguments or result material."""
    output = []
    keys = set(collected.tools) | set(collected.tool_results)
    for key in sorted(keys):
        started = collected.tools.get(key)
        result = collected.tool_results.get(key)
        if started is None and result is None:
            continue
        if result is not None:
            fact = result[0]
        elif started is not None:
            fact = started[0]
        else:
            continue
        output.append(
            ToolObservation(
                owner=fact.tool.owner,
                name=fact.tool.name,
                status=result[0].status if result is not None else "running",
                started_at_ms=started[1] if started is not None else None,
                ended_at_ms=result[1] if result is not None else None,
            )
        )
    return tuple(output)


def _metrics(observation: RunObservation) -> tuple[Metric, ...]:
    """Build identity-free run, model, tool and delivery metric increments."""
    values: list[Metric] = [
        ("run", "total", observation.outcome, 1, observation.duration_ms)
    ]
    values.extend(
        (
            "model",
            step.model or "unknown",
            step.finish or step.code or step.status,
            1,
            max(
                0,
                (step.ended_at_ms or observation.ended_at_ms) - step.started_at_ms,
            ),
        )
        for step in observation.steps
    )
    values.extend(
        (
            "tool",
            f"{tool.owner}:{tool.name}"[:256],
            tool.status,
            1,
            max(
                0,
                (tool.ended_at_ms or observation.ended_at_ms)
                - (tool.started_at_ms or observation.ended_at_ms),
            ),
        )
        for tool in observation.tools
    )
    values.extend(
        ("delivery", "platform", item.status, 1, 0) for item in observation.deliveries
    )
    combined: dict[tuple[str, str, str], tuple[int, int]] = {}
    for dimension, value, result, count, duration_ms in values:
        key = (dimension, value, result)
        previous_count, previous_duration = combined.get(key, (0, 0))
        combined[key] = (previous_count + count, previous_duration + duration_ms)
    return tuple(
        (dimension, value, result, count, duration_ms)
        for (dimension, value, result), (count, duration_ms) in combined.items()
    )


async def _aggregate(session: AsyncSession, observation: RunObservation) -> None:
    """Atomically add each metric to its identity-free local-day bucket."""
    day = datetime.fromtimestamp(observation.retention_at_ms / 1000).astimezone().date()
    day_text = day.isoformat()
    for dimension, value, result, count, duration_ms in _metrics(observation):
        row = await session.scalar(
            select(AIObservationDailyRow).where(
                AIObservationDailyRow.day == day_text,
                AIObservationDailyRow.mode == observation.mode,
                AIObservationDailyRow.trigger == observation.trigger,
                AIObservationDailyRow.dimension == dimension,
                AIObservationDailyRow.value == value,
                AIObservationDailyRow.result == result,
            )
        )
        if row is None:
            session.add(
                AIObservationDailyRow(
                    day=day_text,
                    mode=observation.mode,
                    trigger=observation.trigger,
                    dimension=dimension,
                    value=value,
                    result=result,
                    count=count,
                    duration_ms=duration_ms,
                )
            )
        else:
            row.count += count
            row.duration_ms += duration_ms


async def reduce_terminal(
    session: AsyncSession, run: Run, events: tuple[AIEventRow, ...]
) -> RunObservation:
    """Persist one terminal summary and aggregate exactly once in this transaction."""
    existing = await session.get(AIRunObservationRow, run.id)
    if existing is not None:
        return RunObservation.model_validate(existing.value)
    if (
        run.status == "running"
        or run.ended_at_ms is None
        or run.retention_at_ms is None
    ):
        reason = "不能为未终结的 Run 建立观测摘要"
        raise HarnessError(reason)

    collected, models = await _collect_events(session, events)
    start = collected.started
    if start is None:
        reason = "Run 观测缺少持久启动事实"
        raise HarnessError(reason)
    steps = _step_observations(collected, models)
    tools = _tool_observations(collected)
    observation = RunObservation(
        run_id=run.id,
        channel_id=run.channel_id,
        mode=run.context.mode,
        trigger=_trigger(start),
        outcome=run.status,
        started_at_ms=run.started_at_ms,
        ended_at_ms=run.ended_at_ms,
        duration_ms=max(0, run.ended_at_ms - run.started_at_ms),
        retention_at_ms=run.retention_at_ms,
        error_code=collected.ended.error_code if collected.ended else None,
        error_message=collected.ended.error_message if collected.ended else None,
        inputs=run.inputs,
        interactions=run.interactions,
        task_sources=tuple(task.source for task in start.tasks),
        steps=steps,
        tools=tools,
        deliveries=tuple(
            DeliveryObservation(status=item.status, code=item.code)
            for item in collected.deliveries
        ),
    )
    session.add(
        AIRunObservationRow(
            run_id=run.id,
            channel_id=run.channel_id,
            retention_at_ms=run.retention_at_ms,
            expires_at_ms=run.retention_at_ms + RUN_OBSERVATION_WINDOW_MS,
            value=observation.model_dump(mode="json"),
        )
    )
    await _aggregate(session, observation)
    await session.flush()
    return observation
