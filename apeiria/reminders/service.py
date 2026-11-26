"""Own durable fixed reminders independent from Harness execution."""

import asyncio
import time
from collections.abc import Sequence
from contextlib import suppress
from uuid import uuid4

from nonebot.log import logger
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from apeiria.db import DbWriteGate
from apeiria.db.models import ReminderOccurrenceRow, ReminderTaskRow
from apeiria.failure import report_failure
from apeiria.messaging import MessageRef, Origin
from apeiria.reminders.types import (
    ReminderError,
    ReminderMessageFacts,
    ReminderView,
    Sender,
)

MAX_TEXT_LENGTH = 2000
MAX_FUTURE_MS = 30 * 24 * 60 * 60 * 1000
DEFAULT_MAX_DELAY_MS = 10 * 60 * 1000


class _Job(BaseModel):
    """Capture an occurrence's immutable delivery inputs after durable claim."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    occurrence_id: str
    task_id: str
    version: int
    channel_id: int
    due_at_ms: int
    text: str


class Reminders:
    """Schedule fixed messages with persisted claim and settlement boundaries."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: ReminderMessageFacts,
        sender: Sender,
        *,
        shutdown_timeout: float = 30,
    ) -> None:
        """Bind the shared database and Messaging-owned native delivery boundary."""
        if shutdown_timeout <= 0:
            message = "提醒服务关闭预算必须大于零"
            raise ValueError(message)
        self._gate = gate
        self._messages = messages
        self._sender = sender
        self._shutdown_timeout = shutdown_timeout
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    async def create(
        self, reference: MessageRef, due_at_ms: int, text: str
    ) -> ReminderView:
        """Create a same-conversation reminder from a committed human message."""
        message = await self._messages.resolve(reference)
        if (
            message.direction != "in"
            or message.sender_kind != "user"
            or message.origin.kind not in {"human", "unknown"}
        ):
            raise ReminderError("提醒只能由当前会话中的人类消息创建。")
        if not text.strip() or len(text) > MAX_TEXT_LENGTH:
            raise ReminderError("提醒内容不能为空，且不能超过 2000 个字符。")  # noqa: TRY003
        now = _now_ms()
        if due_at_ms <= now or due_at_ms > now + MAX_FUTURE_MS:
            raise ReminderError("提醒时间必须在未来 30 天内。")  # noqa: TRY003
        task_id = uuid4().hex
        occurrence_id = uuid4().hex
        async with self._gate.write() as session:
            session.add(
                ReminderTaskRow(
                    id=task_id,
                    version=1,
                    state="scheduled",
                    channel_id=message.channel_id,
                    creator=message.sender,
                    source_message_id=message.id,
                    due_at_ms=due_at_ms,
                    max_delay_ms=DEFAULT_MAX_DELAY_MS,
                    text=text.strip(),
                    created_at_ms=now,
                )
            )
            await session.flush()
            session.add(
                ReminderOccurrenceRow(
                    id=occurrence_id,
                    task_id=task_id,
                    version=1,
                    due_at_ms=due_at_ms,
                    state="pending",
                    started_at_ms=None,
                    finished_at_ms=None,
                    result_code=None,
                    message_refs=[],
                )
            )
        self._wake.set()
        return ReminderView(
            id=task_id, due_at_ms=due_at_ms, text=text.strip(), state="pending"
        )

    async def list(self, channel_id: int, creator: str) -> tuple[ReminderView, ...]:
        """List only the current creator's reminders in one conversation."""
        query = (
            select(ReminderTaskRow, ReminderOccurrenceRow)
            .join(
                ReminderOccurrenceRow,
                ReminderOccurrenceRow.task_id == ReminderTaskRow.id,
            )
            .where(
                ReminderTaskRow.channel_id == channel_id,
                ReminderTaskRow.creator == creator,
                ReminderTaskRow.state == "scheduled",
            )
            .order_by(ReminderTaskRow.due_at_ms)
            .limit(100)
        )
        async with self._gate.read() as session:
            rows = await session.execute(query)
            return tuple(
                ReminderView(
                    id=task.id,
                    due_at_ms=task.due_at_ms,
                    text=task.text,
                    state=occurrence.state,
                )
                for task, occurrence in rows
            )

    async def cancel(self, task_id: str, channel_id: int, creator: str) -> bool:
        """Cancel an unclaimed reminder only for its creator and conversation."""
        async with self._gate.write() as session:
            task = await session.get(ReminderTaskRow, task_id)
            if (
                task is None
                or task.channel_id != channel_id
                or task.creator != creator
                or task.state != "scheduled"
            ):
                return False
            occurrence = await session.scalar(
                select(ReminderOccurrenceRow).where(
                    ReminderOccurrenceRow.task_id == task_id,
                    ReminderOccurrenceRow.version == task.version,
                )
            )
            if occurrence is None or occurrence.state != "pending":
                return False
            task.state = "cancelled"
            occurrence.state = "cancelled"
            occurrence.finished_at_ms = _now_ms()
        self._wake.set()
        return True

    async def start(self) -> None:
        """Mark interrupted in-flight effects unknown and start native scheduling."""
        if self._task is not None:
            return
        async with self._gate.write() as session:
            rows = await session.scalars(
                select(ReminderOccurrenceRow).where(
                    ReminderOccurrenceRow.state == "claimed"
                )
            )
            for row in rows:
                row.state = "unknown"
                row.result_code = "interrupted_after_claim"
                row.finished_at_ms = _now_ms()
                task = await session.get(ReminderTaskRow, row.task_id)
                if task is not None:
                    task.state = "completed"
        self._closed = False
        self._task = asyncio.create_task(self._run(), name="apeiria-reminders")

    async def close(self) -> None:
        """Stop scheduling and join an active send within its shutdown budget."""
        self._closed = True
        self._wake.set()
        task = self._task
        if task is None:
            return
        _, pending = await asyncio.wait({task}, timeout=self._shutdown_timeout)
        if pending:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        else:
            task.result()
        self._task = None

    def wake(self) -> None:
        """Wake scheduling after the native driver becomes available."""
        self._wake.set()

    async def _run(self) -> None:
        """Claim due facts in order and never replay an already claimed effect."""
        claim_failures = 0
        delivery_failures = 0
        while not self._closed:
            self._wake.clear()
            try:
                job = await self._claim()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep native lifecycle observable.
                claim_failures += 1
                report_failure("Reminder scheduler claim", claim_failures, exc)
                job = None
            else:
                claim_failures = 0
            if job is None:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=0.5)
                continue
            try:
                deferred = await self._deliver(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - settlement can remain unresolved.
                delivery_failures += 1
                report_failure(
                    f"Reminder {job.task_id} delivery", delivery_failures, exc
                )
                deferred = False
            else:
                delivery_failures = 0
            if deferred:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=30)

    async def _claim(self) -> _Job | None:
        """Persist occurrence recognition before any external delivery begins."""
        now = _now_ms()
        async with self._gate.read() as session:
            candidate = await session.scalar(
                select(ReminderOccurrenceRow.id)
                .where(
                    ReminderOccurrenceRow.state == "pending",
                    ReminderOccurrenceRow.due_at_ms <= now,
                )
                .limit(1)
            )
        if candidate is None:
            return None
        async with self._gate.write() as session:
            rows = await session.execute(
                select(ReminderOccurrenceRow, ReminderTaskRow)
                .join(
                    ReminderTaskRow,
                    ReminderTaskRow.id == ReminderOccurrenceRow.task_id,
                )
                .where(
                    ReminderOccurrenceRow.state == "pending",
                    ReminderOccurrenceRow.due_at_ms <= now,
                )
                .order_by(ReminderOccurrenceRow.due_at_ms)
                .limit(16)
            )
            for occurrence, task in rows:
                if task.state != "scheduled" or task.version != occurrence.version:
                    occurrence.state = "cancelled"
                    occurrence.finished_at_ms = now
                    continue
                if now > occurrence.due_at_ms + task.max_delay_ms:
                    occurrence.state = "missed"
                    occurrence.finished_at_ms = now
                    task.state = "completed"
                    continue
                occurrence.state = "claimed"
                occurrence.started_at_ms = now
                return _Job(
                    occurrence_id=occurrence.id,
                    task_id=task.id,
                    version=task.version,
                    channel_id=task.channel_id,
                    due_at_ms=task.due_at_ms,
                    text=task.text,
                )
        return None

    async def _deliver(self, job: _Job) -> bool:
        """Settle one confirmed or uncertain effect without blind retry."""
        channel = await self._messages.get_channel(job.channel_id)
        if channel is None:
            await self._settle(job, "failed", "channel_unavailable")
            return False
        source = Origin(
            kind="plugin",
            plugin="apeiria.plugins.reminders",
            ref=job.occurrence_id,
        )
        try:
            result = await self._sender(channel, job.text, source, None)
        except asyncio.CancelledError:
            await asyncio.shield(self._settle(job, "unknown", "cancelled_during_send"))
            raise
        except Exception as exc:  # noqa: BLE001 - transport outcome is not inferable.
            logger.warning(
                "Reminder {} delivery outcome is unknown: {}",
                job.task_id,
                type(exc).__name__,
            )
            await self._settle(job, "unknown", "transport_outcome_unknown")
            return False
        if result.status == "failed" and result.code == "bot_disconnected":
            await self._defer(job)
            return True
        refs = [ref.model_dump(mode="json") for ref in result.messages]
        await self._settle(job, result.status, result.code, refs)
        return False

    async def _defer(self, job: _Job) -> None:
        """Release a claim when native preflight proves no platform call occurred."""
        now = _now_ms()
        async with self._gate.write() as session:
            occurrence = await session.get(ReminderOccurrenceRow, job.occurrence_id)
            task = await session.get(ReminderTaskRow, job.task_id)
            if occurrence is None or task is None or occurrence.state != "claimed":
                return
            if now > occurrence.due_at_ms + task.max_delay_ms:
                occurrence.state = "missed"
                occurrence.finished_at_ms = now
                task.state = "completed"
            else:
                occurrence.state = "pending"
                occurrence.started_at_ms = None

    async def _settle(
        self,
        job: _Job,
        state: str,
        code: str | None,
        refs: Sequence[dict[str, int]] | None = None,
    ) -> None:
        """Commit the observed result separately from the platform operation."""
        async with self._gate.write() as session:
            occurrence = await session.get(ReminderOccurrenceRow, job.occurrence_id)
            task = await session.get(ReminderTaskRow, job.task_id)
            if occurrence is None or task is None or occurrence.state != "claimed":
                return
            occurrence.state = state
            occurrence.result_code = code
            occurrence.finished_at_ms = _now_ms()
            occurrence.message_refs = list(refs or [])
            task.state = "completed"


def _now_ms() -> int:
    """Return current UTC epoch milliseconds for persisted schedule boundaries."""
    return time.time_ns() // 1_000_000
