"""Run one finite worker per active channel without retaining idle tasks."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from contextvars import Context
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from nonebot.log import logger

from apeiria.harness.runtime import claims, judgment
from apeiria.harness.types import (
    DEFAULT_PERSONA,
    ContextSnapshot,
    HarnessError,
    Persona,
    Run,
)
from apeiria.lifecycle import drain

if TYPE_CHECKING:
    from apeiria.harness.runtime.service import Harness


@dataclass(slots=True)
class _ControlGate:
    """Serialize one channel's control operations with deterministic cleanup."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


class ChannelWorkers:
    """Own finite channel tasks, pause state and one control gate per channel."""

    def __init__(self) -> None:
        """Start empty; construction creates no task or background resource."""
        self._tasks: dict[int, tuple[asyncio.Task[None], asyncio.Event]] = {}
        self._gates: dict[int, _ControlGate] = {}
        self._paused: set[int] = set()

    def task(self, channel_id: int) -> asyncio.Task[None] | None:
        """Return the channel's current worker without exposing its signal event."""
        current = self._tasks.get(channel_id)
        return current[0] if current is not None else None

    def signal(self, channel_id: int) -> asyncio.Event | None:
        """Return the channel's wake hint while a worker is running."""
        current = self._tasks.get(channel_id)
        return current[1] if current is not None else None

    def paused(self, channel_id: int) -> bool:
        """Report whether control currently suspends dispatch for this channel."""
        return channel_id in self._paused

    def running(self) -> tuple[asyncio.Task[None], ...]:
        """Return every current worker task for shutdown coordination."""
        return tuple(task for task, _ in self._tasks.values())

    def owns_current(self) -> bool:
        """Report whether the caller is itself one of the running workers."""
        return any(task is asyncio.current_task() for task in self.running())

    def register(
        self, channel_id: int, task: asyncio.Task[None], signal: asyncio.Event
    ) -> None:
        """Retain the new worker and its wake hint for later hints."""
        self._tasks[channel_id] = task, signal

    def release(self, channel_id: int) -> None:
        """Remove the worker only while the caller is that worker."""
        task = self.task(channel_id)
        if task is not None and task is asyncio.current_task():
            self._tasks.pop(channel_id)

    @asynccontextmanager
    async def control(
        self,
        channel_id: int,
        *,
        enabled: Callable[[], bool],
        wake: Callable[[int], None],
    ) -> AsyncGenerator[None]:
        """Serialize channel control and pause dispatch until the body settles."""
        gate = self._gates.get(channel_id)
        if gate is None:
            gate = _ControlGate()
            self._gates[channel_id] = gate
        gate.users += 1
        try:
            async with gate.lock:
                self._paused.add(channel_id)
                try:
                    yield
                finally:
                    self._paused.discard(channel_id)
                    if enabled():
                        wake(channel_id)
        finally:
            gate.users -= 1
            if gate.users == 0:
                self._gates.pop(channel_id, None)


def now() -> float:
    """Read the event loop's monotonic clock for bounded collection."""
    return asyncio.get_running_loop().time()


async def wait_for_wake(wake: asyncio.Event, delay: float) -> bool:
    """Wait for a new input, returning false when the quiet timer expires."""
    try:
        async with asyncio.timeout(delay):
            await wake.wait()
    except TimeoutError:
        return False
    return True


async def collect(harness: Harness, channel_id: int, wake: asyncio.Event) -> bool:
    """Collect pending input until quiet or its fixed maximum wait expires."""
    if not await harness.runtime.runs.pending(
        channel_id, limit=1
    ) and not await harness.runtime.runs.pending_interactions(channel_id, limit=1):
        return False
    quiet = harness.runtime.settings.debounce_seconds
    maximum = harness.runtime.settings.max_wait_seconds
    if quiet == 0 or maximum == 0:
        return True
    started = now()
    last_input = started
    while True:
        current = now()
        if current - started >= maximum:
            return True
        remaining = min(quiet - (current - last_input), maximum - (current - started))
        if remaining <= 0:
            if wake.is_set():
                wake.clear()
                last_input = current
                continue
            return True
        if not await wait_for_wake(wake, remaining):
            if wake.is_set():
                wake.clear()
                last_input = now()
                continue
            return True
        wake.clear()
        last_input = now()


def wake(harness: Harness, channel_id: int) -> None:
    """Use an event only as a hint to inspect committed pending input."""
    if harness.closing or harness.channels.paused(channel_id):
        return
    signal = harness.channels.signal(channel_id)
    if signal is not None:
        signal.set()
        return
    signal = asyncio.Event()
    task = asyncio.create_task(work(harness, channel_id, signal), context=Context())
    harness.channels.register(channel_id, task, signal)


async def settle_channel(
    harness: Harness,
    channel_id: int,
    *,
    cancel_worker: bool,
    active_error: str,
) -> bool:
    """Stop or await channel work and require the Run owner to be idle."""
    worker = harness.channels.task(channel_id)
    active = await harness.runtime.runs.active(channel_id)
    had_work = worker is not None or active is not None
    if worker is not None and worker is not asyncio.current_task():
        if cancel_worker:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        else:
            await asyncio.shield(worker)
    await harness.runtime.runner.background_tasks.cancel_channel(channel_id)
    if await harness.runtime.runs.active(channel_id) is not None:
        raise HarnessError(active_error)
    return had_work


async def execute(
    harness: Harness,
    run: Run,
    persona: Persona | None,
    snapshot: ContextSnapshot | None,
    wake: asyncio.Event,
) -> None:
    """Prepare committed context before invoking the bounded model runner."""
    context_values = {reference.id: reference for reference in run.inputs}
    context_values.update({task.source.id: task.source for task in run.tasks})
    if (
        not run.inputs
        and (run.tasks or run.interactions)
        and harness.runtime.contexts is not None
    ):
        latest = await harness.runtime.contexts.latest_reference(run.channel_id)
        if latest is not None:
            context_values[latest.id] = latest
    context_inputs = tuple(context_values[key] for key in sorted(context_values))
    try:
        context = (
            await harness.runtime.contexts.prepare(snapshot, context_inputs)
            if harness.runtime.contexts and snapshot and context_inputs
            else None
        )
    except Exception:
        await harness.runtime.runs.finish(
            run.id,
            "failed",
            error_code="context_prepare",
            error_message="会话上下文准备失败，本轮未开始",
        )
        raise
    assert harness.runtime.settings.model is not None
    await harness.runtime.runner.execute(
        run,
        harness.runtime.settings.model,
        owners=harness.runtime.owners,
        timeout=harness.runtime.settings.timeout,
        max_steps=harness.runtime.settings.max_steps,
        persona=persona.body if persona else DEFAULT_PERSONA,
        context=context,
        yield_event=wake,
    )


async def next_run(  # noqa: C901 - coordinate message and task triggers.
    harness: Harness, channel_id: int, wake: asyncio.Event
) -> tuple[Run, Persona | None, ContextSnapshot | None] | None:
    """Collect pending input and claim one run, retrying concurrent wakeups."""
    while not harness.closing:
        wake.clear()
        if await harness.runtime.runs.active(channel_id) is not None or (
            harness.runtime.attention is not None
            and await harness.runtime.attention.active(channel_id) is not None
        ):
            raise HarnessError("会话存在未收束执行，请先核对持久事实并恢复")
        if await collect(harness, channel_id, wake):
            ready_inputs = await harness.runtime.runs.pending(
                channel_id, limit=1, ready=True
            )
            ready_interactions = await harness.runtime.runs.pending_interactions(
                channel_id, limit=1, ready=True
            )
            if not ready_inputs and not ready_interactions:
                await judgment.attend(harness, channel_id, wake)
            run, persona, snapshot = await claims.claim_owned(harness, channel_id)
            if run is not None:
                return run, persona, snapshot
        if harness.runtime.agent_tasks is not None:
            tasks = await harness.runtime.agent_tasks.reserve_due(channel_id)
            if tasks:
                run, persona, snapshot = await claims.claim_owned(
                    harness, channel_id, tasks
                )
                if run is not None:
                    return run, persona, snapshot
        if not wake.is_set():
            pending = await harness.runtime.runs.pending(channel_id, limit=1)
            pending_interactions = await harness.runtime.runs.pending_interactions(
                channel_id, limit=1
            )
            if not pending and not pending_interactions:
                return None
    return None


async def execute_owned(
    harness: Harness,
    run: Run,
    persona: Persona | None,
    snapshot: ContextSnapshot | None,
    wake: asyncio.Event,
) -> bool:
    """Execute one claimed run and stop only when its durable state is uncertain."""
    try:
        await execute(harness, run, persona, snapshot, wake)
    except asyncio.CancelledError:
        cleanup = asyncio.create_task(claims.cancel(harness, run), context=Context())
        await drain(cleanup)
        raise
    except Exception:  # noqa: BLE001 - supervise independent conversations.
        logger.error(
            "AI run {} in channel {} failed; inspect its execution facts, "
            "no effects will be automatically replayed",
            run.id,
            run.channel_id,
        )
        current = await harness.runtime.runs.get(run.id)
        if current is None or current.status == "running":
            logger.error(
                "AI channel {} stopped with unsettled run {}; "
                "recovery is required before continuing",
                run.channel_id,
                run.id,
            )
            return False
    current = await harness.runtime.runs.get(run.id)
    if (
        harness.runtime.agent_tasks is not None
        and current is not None
        and current.status != "running"
    ):
        await harness.runtime.agent_tasks.settle_run(run.id, current.status)
    return True


async def release_worker(harness: Harness, channel_id: int, *, idle: bool) -> None:
    """Remove the worker and hand off any input committed at the idle boundary."""
    harness.channels.release(channel_id)
    if not idle or not harness.enabled or harness.channels.paused(channel_id):
        return
    try:
        if await harness.runtime.runs.pending(channel_id, limit=1):
            wake(harness, channel_id)
    except Exception:  # noqa: BLE001 - preserve the worker's original result.
        logger.error("AI channel {} could not hand off newly pending input", channel_id)


async def work(harness: Harness, channel_id: int, wake_event: asyncio.Event) -> None:
    """Serialize one conversation without retaining idle tasks indefinitely."""
    idle = False
    try:
        while not harness.closing:
            claimed = await next_run(harness, channel_id, wake_event)
            if claimed is None:
                idle = True
                return
            run, persona, snapshot = claimed
            if not await execute_owned(harness, run, persona, snapshot, wake_event):
                return
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - make detached worker failure observable.
        logger.exception(
            "AI channel {} worker stopped; inspect persistence before restarting",
            channel_id,
        )
    finally:
        await release_worker(harness, channel_id, idle=idle)
