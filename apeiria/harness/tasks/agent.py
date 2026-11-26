"""Own persisted one-shot instructions submitted to the Harness scheduler."""

import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import ConfigDict
from sqlalchemy import select

from apeiria.db import DbWriteGate
from apeiria.db.models import ScheduledTaskOccurrenceRow, ScheduledTaskRow
from apeiria.harness.types import Outcome, Run, ScheduledTask, Value
from apeiria.messaging import MessageReader, MessageRef

MAX_INSTRUCTION_LENGTH = 2000
MAX_FUTURE_MS = 30 * 24 * 60 * 60 * 1000
DEFAULT_MAX_DELAY_MS = 10 * 60 * 1000
MAX_RESERVED_TASKS = 16


class AgentTaskError(ValueError):
    """Reject a scheduled instruction without a valid source or owner scope."""

    def __init__(self, message: str) -> None:
        """Keep a stable user-facing failure without exposing persistence details."""
        super().__init__(message)


class AgentTaskView(Value):
    """Return one detached task definition and its occurrence state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    due_at_ms: int
    instruction: str
    state: str


class AgentTasks:
    """Persist creator-scoped tasks and bind each occurrence to one Harness Run."""

    def __init__(self, gate: DbWriteGate, messages: MessageReader) -> None:
        """Bind the task owner to shared database and Messaging facts."""
        self._gate = gate
        self._messages = messages

    async def create(
        self, source: MessageRef, due_at_ms: int, instruction: str
    ) -> AgentTaskView:
        """Create a same-conversation task from a persisted human instruction."""
        message = await self._messages.resolve(source)
        if (
            message.direction != "in"
            or message.sender_kind != "user"
            or message.sender_bot_confirmed
            or message.origin.kind not in {"human", "unknown"}
        ):
            raise AgentTaskError("定时任务必须由当前会话中的人类消息创建。")
        value = instruction.strip()
        now = _now_ms()
        if not value or len(value) > MAX_INSTRUCTION_LENGTH:
            raise AgentTaskError("任务内容不能为空，且不能超过 2000 个字符。")  # noqa: TRY003
        if due_at_ms <= now or due_at_ms > now + MAX_FUTURE_MS:
            raise AgentTaskError("执行时间必须在未来 30 天内。")  # noqa: TRY003
        identity = uuid4().hex
        occurrence_id = uuid4().hex
        async with self._gate.write() as session:
            session.add(
                ScheduledTaskRow(
                    id=identity,
                    version=1,
                    state="scheduled",
                    channel_id=message.channel_id,
                    creator=message.sender,
                    source_message_id=message.id,
                    source_seq=message.seq,
                    due_at_ms=due_at_ms,
                    max_delay_ms=DEFAULT_MAX_DELAY_MS,
                    instruction=value,
                    created_at_ms=now,
                )
            )
            await session.flush()
            session.add(
                ScheduledTaskOccurrenceRow(
                    id=occurrence_id,
                    task_id=identity,
                    version=1,
                    due_at_ms=due_at_ms,
                    state="pending",
                    run_id=None,
                    started_at_ms=None,
                    finished_at_ms=None,
                    result_code=None,
                )
            )
        return AgentTaskView(
            id=identity,
            due_at_ms=due_at_ms,
            instruction=value,
            state="pending",
        )

    async def list(self, channel_id: int, creator: str) -> tuple[AgentTaskView, ...]:
        """List only the creator's tasks in one conversation."""
        query = (
            select(ScheduledTaskRow, ScheduledTaskOccurrenceRow)
            .join(
                ScheduledTaskOccurrenceRow,
                ScheduledTaskOccurrenceRow.task_id == ScheduledTaskRow.id,
            )
            .where(
                ScheduledTaskRow.channel_id == channel_id,
                ScheduledTaskRow.creator == creator,
                ScheduledTaskRow.state.in_(("scheduled", "cancel_requested")),
            )
            .order_by(ScheduledTaskRow.due_at_ms)
            .limit(100)
        )
        async with self._gate.read() as session:
            rows = await session.execute(query)
            return tuple(
                AgentTaskView(
                    id=task.id,
                    due_at_ms=task.due_at_ms,
                    instruction=task.instruction,
                    state=occurrence.state,
                )
                for task, occurrence in rows
            )

    async def cancel(self, identity: str, channel_id: int, creator: str) -> bool:
        """Cancel a pending task only for its creator and conversation."""
        async with self._gate.write() as session:
            task = await session.get(ScheduledTaskRow, identity)
            if (
                task is None
                or task.channel_id != channel_id
                or task.creator != creator
                or task.state not in {"scheduled", "cancel_requested"}
            ):
                return False
            occurrence = await session.scalar(
                select(ScheduledTaskOccurrenceRow).where(
                    ScheduledTaskOccurrenceRow.task_id == identity,
                    ScheduledTaskOccurrenceRow.version == task.version,
                )
            )
            if occurrence is None:
                return False
            if occurrence.state in {"pending", "reserved"}:
                occurrence.state = "cancelled"
                occurrence.finished_at_ms = _now_ms()
                task.state = "cancelled"
            elif occurrence.state == "claimed":
                occurrence.state = "cancel_requested"
                task.state = "cancel_requested"
            else:
                return False
            return True

    async def due_channels(self, *, now_ms: int | None = None) -> tuple[int, ...]:
        """Return distinct channels with due, unexpired task occurrences."""
        now = _now_ms() if now_ms is None else now_ms
        async with self._gate.read() as session:
            rows = await session.execute(
                select(ScheduledTaskRow.channel_id)
                .join(
                    ScheduledTaskOccurrenceRow,
                    ScheduledTaskOccurrenceRow.task_id == ScheduledTaskRow.id,
                )
                .where(
                    ScheduledTaskOccurrenceRow.state == "pending",
                    ScheduledTaskOccurrenceRow.due_at_ms <= now,
                    ScheduledTaskRow.state == "scheduled",
                )
                .distinct()
                .order_by(ScheduledTaskRow.channel_id)
            )
            return tuple(rows.scalars())

    async def reserve_due(
        self, channel_id: int, *, now_ms: int | None = None, limit: int = 4
    ) -> tuple[ScheduledTask, ...]:
        """Reserve due tasks before any Run is started; expire stale occurrences."""
        now = _now_ms() if now_ms is None else now_ms
        if channel_id < 1 or not 1 <= limit <= MAX_RESERVED_TASKS:
            raise AgentTaskError("任务预留范围无效。")
        result: list[ScheduledTask] = []
        async with self._gate.write() as session:
            rows = await session.execute(
                select(ScheduledTaskOccurrenceRow, ScheduledTaskRow)
                .join(
                    ScheduledTaskRow,
                    ScheduledTaskRow.id == ScheduledTaskOccurrenceRow.task_id,
                )
                .where(
                    ScheduledTaskRow.channel_id == channel_id,
                    ScheduledTaskRow.state == "scheduled",
                    ScheduledTaskOccurrenceRow.state == "pending",
                    ScheduledTaskOccurrenceRow.due_at_ms <= now,
                )
                .order_by(ScheduledTaskOccurrenceRow.due_at_ms)
                .limit(limit * 2)
            )
            for occurrence, task in rows:
                if task.version != occurrence.version:
                    occurrence.state = "cancelled"
                    occurrence.finished_at_ms = now
                    continue
                if now > occurrence.due_at_ms + task.max_delay_ms:
                    occurrence.state = "missed"
                    occurrence.finished_at_ms = now
                    task.state = "completed"
                    continue
                occurrence.state = "reserved"
                occurrence.started_at_ms = now
                result.append(
                    ScheduledTask(
                        id=occurrence.id,
                        version=occurrence.version,
                        channel_id=task.channel_id,
                        creator=task.creator,
                        source=MessageRef(
                            id=task.source_message_id,
                            channel_id=task.channel_id,
                            seq=task.source_seq,
                        ),
                        due_at_ms=occurrence.due_at_ms,
                        instruction=task.instruction,
                    )
                )
                if len(result) >= limit:
                    break
        return tuple(result)

    async def bind(self, run_id: str, tasks: tuple[ScheduledTask, ...]) -> bool:
        """Bind reserved occurrences to a proposed Run before its start fact."""
        if not run_id or not tasks:
            return False
        now = _now_ms()
        async with self._gate.write() as session:
            for task in tasks:
                row = await session.get(ScheduledTaskOccurrenceRow, task.id)
                definition = (
                    await session.get(ScheduledTaskRow, row.task_id) if row else None
                )
                if (
                    row is None
                    or definition is None
                    or row.state != "reserved"
                    or row.version != task.version
                    or definition.state != "scheduled"
                ):
                    return False
            for task in tasks:
                row = await session.get(ScheduledTaskOccurrenceRow, task.id)
                assert row is not None
                row.state = "claimed"
                row.run_id = run_id
                row.started_at_ms = now
        return True

    async def active_for_run(self, run_id: str) -> tuple[ScheduledTask, ...]:
        """Return only task occurrences that remain authorized for this Run."""
        async with self._gate.read() as session:
            rows = await session.execute(
                select(ScheduledTaskOccurrenceRow, ScheduledTaskRow)
                .join(
                    ScheduledTaskRow,
                    ScheduledTaskRow.id == ScheduledTaskOccurrenceRow.task_id,
                )
                .where(
                    ScheduledTaskOccurrenceRow.run_id == run_id,
                    ScheduledTaskOccurrenceRow.state == "claimed",
                )
            )
            return tuple(
                ScheduledTask(
                    id=occurrence.id,
                    version=occurrence.version,
                    channel_id=task.channel_id,
                    creator=task.creator,
                    source=MessageRef(
                        id=task.source_message_id,
                        channel_id=task.channel_id,
                        seq=task.source_seq,
                    ),
                    due_at_ms=occurrence.due_at_ms,
                    instruction=task.instruction,
                )
                for occurrence, task in rows
            )

    async def cancelled_for_run(self, run_id: str) -> tuple[str, ...]:
        """Return bounded identities whose cancellation awaits a safe point."""
        async with self._gate.read() as session:
            return tuple(
                await session.scalars(
                    select(ScheduledTaskOccurrenceRow.id)
                    .where(
                        ScheduledTaskOccurrenceRow.run_id == run_id,
                        ScheduledTaskOccurrenceRow.state == "cancel_requested",
                    )
                    .limit(MAX_RESERVED_TASKS)
                )
            )

    async def release(self, tasks: tuple[ScheduledTask, ...]) -> None:
        """Return only unstarted reservations to pending state."""
        now = _now_ms()
        async with self._gate.write() as session:
            for task in tasks:
                row = await session.get(ScheduledTaskOccurrenceRow, task.id)
                definition = (
                    await session.get(ScheduledTaskRow, row.task_id) if row else None
                )
                if row is None or definition is None or row.state != "reserved":
                    continue
                if now > row.due_at_ms + definition.max_delay_ms:
                    row.state = "missed"
                    row.finished_at_ms = now
                    definition.state = "completed"
                else:
                    row.state = "pending"
                    row.started_at_ms = None

    async def unbind(self, run_id: str, tasks: tuple[ScheduledTask, ...]) -> None:
        """Release task claims that were not committed into the target Run."""
        now = _now_ms()
        async with self._gate.write() as session:
            for task in tasks:
                row = await session.get(ScheduledTaskOccurrenceRow, task.id)
                definition = (
                    await session.get(ScheduledTaskRow, row.task_id) if row else None
                )
                if (
                    row is None
                    or definition is None
                    or row.state != "claimed"
                    or row.run_id != run_id
                ):
                    continue
                if now > row.due_at_ms + definition.max_delay_ms:
                    row.state = "missed"
                    row.finished_at_ms = now
                    definition.state = "completed"
                else:
                    row.state = "pending"
                    row.run_id = None
                    row.started_at_ms = None

    async def recover(self, run_lookup: RunLookup) -> None:
        """Release pre-Run reservations and settle claimed work from Run facts."""
        async with self._gate.read() as session:
            rows = tuple(
                (
                    row.id,
                    row.state,
                    row.run_id,
                )
                for row in await session.scalars(
                    select(ScheduledTaskOccurrenceRow).where(
                        ScheduledTaskOccurrenceRow.state.in_(
                            ("reserved", "claimed", "cancel_requested")
                        )
                    )
                )
            )
        for identity, state, run_id in rows:
            if state == "reserved" or run_id is None:
                await self._recover_unbound(identity)
                continue
            run = await run_lookup(run_id)
            if run is None or identity not in {task.id for task in run.tasks}:
                await self._recover_unbound(identity)
            elif run.status != "running":
                await self._settle_occurrence(identity, run_id, run.status)

    async def settle_run(self, run_id: str, outcome: Outcome) -> None:
        """Associate terminal Run status with every claimed task occurrence."""
        async with self._gate.read() as session:
            identities = tuple(
                await session.scalars(
                    select(ScheduledTaskOccurrenceRow.id).where(
                        ScheduledTaskOccurrenceRow.run_id == run_id,
                        ScheduledTaskOccurrenceRow.state.in_(
                            ("claimed", "cancel_requested")
                        ),
                    )
                )
            )
        for identity in identities:
            await self._settle_occurrence(identity, run_id, outcome)

    async def _recover_unbound(self, identity: str) -> None:
        """Release a reservation only when no Run start fact owns it."""
        now = _now_ms()
        async with self._gate.write() as session:
            row = await session.get(ScheduledTaskOccurrenceRow, identity)
            task = await session.get(ScheduledTaskRow, row.task_id) if row else None
            if (
                row is None
                or task is None
                or row.state not in {"reserved", "claimed", "cancel_requested"}
            ):
                return
            if row.state == "cancel_requested":
                row.state = "cancelled"
                row.result_code = "cancelled_by_creator"
                row.finished_at_ms = now
                task.state = "cancelled"
                return
            if now > row.due_at_ms + task.max_delay_ms:
                row.state = "missed"
                row.finished_at_ms = now
                task.state = "completed"
            else:
                row.state = "pending"
                row.run_id = None
                row.started_at_ms = None

    async def _settle_occurrence(
        self, identity: str, run_id: str, outcome: Outcome
    ) -> None:
        """Persist a known Run association without requeuing its model work."""
        now = _now_ms()
        state = (
            "completed"
            if outcome in {"finished", "silent"}
            else "unknown"
            if outcome in {"interrupted", "cancelled"}
            else "failed"
        )
        async with self._gate.write() as session:
            row = await session.get(ScheduledTaskOccurrenceRow, identity)
            task = await session.get(ScheduledTaskRow, row.task_id) if row else None
            if (
                row is None
                or task is None
                or row.state not in {"claimed", "cancel_requested"}
                or row.run_id != run_id
            ):
                return
            cancelled = row.state == "cancel_requested"
            row.state = "cancelled" if cancelled else state
            row.result_code = "cancelled_by_creator" if cancelled else outcome
            row.finished_at_ms = now
            task.state = "cancelled" if cancelled else "completed"


RunLookup = Callable[[str], Awaitable[Run | None]]


def parse_due_at(value: str) -> int:
    """Parse an ISO-8601 timestamp that includes an explicit UTC offset."""
    try:
        due = datetime.fromisoformat(value)
    except ValueError as exc:
        raise AgentTaskError("时间格式应为带时区的 ISO-8601 时间。") from exc  # noqa: TRY003
    if due.tzinfo is None or due.utcoffset() is None:
        raise AgentTaskError("任务时间必须明确包含时区偏移。")
    return int(due.astimezone(UTC).timestamp() * 1000)


def _now_ms() -> int:
    """Return UTC epoch milliseconds for durable schedule boundaries."""
    return time.time_ns() // 1_000_000
