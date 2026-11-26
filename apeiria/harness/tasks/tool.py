"""Own local background tool execution against durable Harness task facts."""

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import Context
from time import monotonic
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from nonebot.log import logger
from pydantic import BaseModel

from apeiria.harness.tools.authoring import ToolContext
from apeiria.harness.tools.context import (
    CallScope,
    ContextFactory,
    ToolCallContext,
    close_context,
)
from apeiria.harness.tools.definitions import BackgroundHandler
from apeiria.harness.types import (
    BackgroundTaskResult,
    HarnessError,
    Invocation,
    ReviewObservation,
    ToolError,
    ToolOutput,
    ToolResultSlice,
    ToolTaskStarted,
)

if TYPE_CHECKING:
    from apeiria.harness.facts.tasks import ToolTaskFacts

BACKGROUND_TASK_TIMEOUT = 300
MAX_BACKGROUND_TASKS = 16
MAX_BACKGROUND_TASKS_PER_RUN = 4
BackgroundAuthorization = Callable[[ToolContext], Awaitable[bool]]


class ToolTasks:
    """Run bounded read handlers while retaining independent task and result facts."""

    def __init__(self, facts: ToolTaskFacts) -> None:
        """Bind persistence without starting any task or scheduler."""
        self._facts = facts
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._started: dict[str, ToolTaskStarted] = {}
        self._finished: dict[str, asyncio.Event] = {}
        self._closing = False
        self._lock = asyncio.Lock()

    async def start(
        self,
        invocation: Invocation,
        handler: BackgroundHandler,
        arguments: BaseModel,
        context: ToolCallContext,
        review: ReviewObservation | None,
        contexts: ContextFactory,
        authorize: BackgroundAuthorization | None = None,
    ) -> str:
        """Serialize capacity reservation, durable intent and local scheduling."""
        async with self._lock:
            return await self._start(
                invocation, handler, arguments, context, review, contexts, authorize
            )

    async def _start(
        self,
        invocation: Invocation,
        handler: BackgroundHandler,
        arguments: BaseModel,
        context: ToolCallContext,
        review: ReviewObservation | None,
        contexts: ContextFactory,
        authorize: BackgroundAuthorization | None,
    ) -> str:
        """Persist one task under the admission lock before scheduling its handler."""
        if self._closing or not invocation.background:
            raise HarnessError("后台任务不可用或工具未声明后台执行")
        active = sum(not task.done() for task in self._tasks.values())
        active_run = sum(
            not task.done() and self._started[task_id].run_id == context.run_id
            for task_id, task in self._tasks.items()
        )
        if active >= MAX_BACKGROUND_TASKS or active_run >= MAX_BACKGROUND_TASKS_PER_RUN:
            raise HarnessError("后台任务并发上限已达到")
        identity = uuid4().hex
        if context.step_id is None:
            raise HarnessError("后台任务缺少所属模型步骤")
        sources = tuple(
            {
                reference.id: reference
                for reference in (*context.inputs, *context.background)
            }.values()
        )
        write = asyncio.create_task(
            self._facts.start_tool_task(
                identity,
                context.run_id,
                context.step_id,
                invocation,
                generation=context.generation,
                sources=sources,
                review_ref=review.material_ref if review else None,
            ),
            context=Context(),
        )
        try:
            started = await asyncio.shield(write)
        except asyncio.CancelledError:
            while not write.done():
                try:
                    await asyncio.shield(write)
                except asyncio.CancelledError:
                    continue
            started = write.result()
            await self._complete(started, "cancelled", code="cancelled_before_start")
            raise
        self._started[identity] = started
        self._finished[identity] = asyncio.Event()
        try:
            task = asyncio.create_task(
                self._execute(
                    started,
                    invocation,
                    handler,
                    arguments,
                    context,
                    contexts,
                    authorize,
                ),
                name=f"apeiria-tool-task-{identity}",
                context=Context(),
            )
        except RuntimeError:
            await self._complete(started, "interrupted", code="scheduler_unavailable")
            raise
        self._tasks[identity] = task
        return identity

    async def wait(
        self,
        run_id: str,
        task_id: str,
        timeout: float,  # noqa: ASYNC109 - tool schema supplies a bounded wait.
        yield_event: asyncio.Event | None,
    ) -> Literal["completed", "running"]:
        """Wait for task completion or safe-point input without cancelling work."""
        task = await self._owned(run_id, task_id)
        if task.status != "running":
            return "completed"
        completion = self._finished.get(task_id)
        if completion is None:
            return "running"
        if yield_event is not None and yield_event.is_set():
            yield_event.clear()
            return "running"
        done_waiter = asyncio.create_task(completion.wait(), context=Context())
        waiters: set[asyncio.Task[bool]] = {done_waiter}
        wake_waiter: asyncio.Task[bool] | None = None
        if yield_event is not None:
            wake_waiter = asyncio.create_task(yield_event.wait(), context=Context())
            waiters.add(wake_waiter)
        try:
            async with asyncio.timeout(timeout):
                completed, _ = await asyncio.wait(
                    waiters, return_when=asyncio.FIRST_COMPLETED
                )
        except TimeoutError:
            return "running"
        else:
            if yield_event is not None and wake_waiter in completed:
                yield_event.clear()
            return "completed" if done_waiter in completed else "running"
        finally:
            for waiter in waiters:
                waiter.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)

    async def cancel(self, run_id: str, task_id: str) -> bool:
        """Cancel one Run-owned task and wait for local result settlement."""
        task = await self._owned(run_id, task_id)
        if task.status != "running":
            return False
        async with self._lock:
            await self._cancel_local((task_id,))
        return True

    async def read(
        self, run_id: str, task_id: str, start: int, length: int
    ) -> ToolResultSlice:
        """Read an exact task result only through its associated Run."""
        await self._owned(run_id, task_id)
        return await self._facts.read_background_task(run_id, task_id, start, length)

    async def cancel_run(self, run_id: str) -> None:
        """Cancel all work of one Run and settle even not-yet-started handlers."""
        async with self._lock:
            await self._cancel_local(
                tuple(
                    identity
                    for identity, started in self._started.items()
                    if started.run_id == run_id
                )
            )

    async def cancel_channel(self, channel_id: int) -> None:
        """Drain channel work including tasks left by already-ended Runs."""
        async with self._lock:
            await self._cancel_local(
                tuple(
                    identity
                    for identity, started in self._started.items()
                    if any(
                        source.channel_id == channel_id for source in started.sources
                    )
                )
            )

    async def _cancel_local(self, identities: tuple[str, ...]) -> None:
        """Settle cancellation before returning control to the lifecycle owner."""
        selected = [
            (identity, self._tasks[identity])
            for identity in identities
            if identity in self._tasks
        ]
        for _, task in selected:
            if not task.done():
                task.cancel()
        results = await asyncio.gather(
            *(task for _, task in selected), return_exceptions=True
        )
        for (identity, task), result in zip(selected, results, strict=True):
            if task.cancelled() and identity in self._started:
                await self._complete(
                    self._started[identity], "cancelled", code="cancelled_before_start"
                )
                self._retire(identity)
            elif isinstance(result, BaseException) and not isinstance(
                result, asyncio.CancelledError
            ):
                raise result

    async def close(self) -> None:
        """Stop task admission and drain every task before persistence closes."""
        async with self._lock:
            self._closing = True
            await self._cancel_local(tuple(self._tasks))

    async def recover(self) -> None:
        """Mark pre-restart tasks interrupted; never rerun their handlers."""
        for started in await self._facts.unsettled_background_tasks():
            await self._complete(started, "interrupted", code="process_restart")

    async def _owned(self, run_id: str, task_id: str) -> BackgroundTaskResult:
        """Resolve one exact persisted task under its originating Run."""
        task = next(
            (
                item
                for item in await self._facts.background_tasks(run_id)
                if item.task_id == task_id
            ),
            None,
        )
        if task is None:
            raise HarnessError("后台任务不属于当前执行")
        return task

    def _retire(self, task_id: str) -> None:
        """Release finished task objects while durable facts remain queryable."""
        self._tasks.pop(task_id, None)
        self._started.pop(task_id, None)
        self._finished.pop(task_id, None)

    async def _execute(
        self,
        started: ToolTaskStarted,
        invocation: Invocation,
        handler: BackgroundHandler,
        arguments: BaseModel,
        context: ToolCallContext,
        contexts: ContextFactory,
        authorize: BackgroundAuthorization | None,
    ) -> None:
        """Run one handler with an independent deadline and scoped capabilities."""
        background_context = contexts.for_background(
            invocation,
            CallScope(
                run_id=context.run_id,
                step_id=started.step_id,
                generation=started.generation,
                channel=context.channel,
                inputs=context.inputs,
                background=context.background,
                tasks=(),
            ),
            started.tool.effects,
            monotonic() + BACKGROUND_TASK_TIMEOUT,
        )
        handler_started = False
        try:
            async with asyncio.timeout(BACKGROUND_TASK_TIMEOUT):
                background_context.check()
                if authorize is not None and not await authorize(background_context):
                    await self._complete(
                        started,
                        "failed",
                        output=ToolOutput(
                            phase="not_started",
                            error=ToolError(
                                code="access_revoked",
                                message="后台动作开始前授权已失效",
                            ),
                        ),
                        code="access_revoked",
                    )
                    return
                handler_started = True
                output = await handler(
                    arguments.model_copy(deep=True), background_context
                )
            output = background_context.observations.merge(output)
            if output.status == "success":
                await self._complete(started, "success", output=output)
            elif output.unknown or (
                started.tool.effects == "action" and output.status == "unknown"
            ):
                await self._complete(
                    started, "unknown", output=output, code="effect_unknown"
                )
            else:
                await self._complete(
                    started, "failed", output=output, code="handler_failed"
                )
        except asyncio.CancelledError:
            signal = self._finished.get(started.task_id)
            if signal is not None and signal.is_set():
                raise
            if started.tool.effects == "action" and handler_started:
                output = background_context.observations.merge(
                    ToolOutput(
                        phase="cancelled",
                        unknown=True,
                        error=ToolError(
                            code="cancelled_unknown",
                            message="取消时行动效果可能已发生，结果未知",
                        ),
                    )
                )
                await self._complete(
                    started,
                    "unknown",
                    output=output,
                    code="cancelled_unknown",
                )
            else:
                await self._complete(started, "cancelled", code="cancelled")
            raise
        except TimeoutError:
            status = (
                "unknown"
                if started.tool.effects == "action" and handler_started
                else "failed"
            )
            output = background_context.observations.merge(
                ToolOutput(
                    phase="timeout",
                    unknown=status == "unknown",
                    error=ToolError(code="deadline", message="后台任务期限已到"),
                )
            )
            await self._complete(
                started,
                status,
                output=output,
                code="deadline",
            )
        except Exception as exc:  # noqa: BLE001 - read failures become durable results.
            logger.warning(
                "Background tool {} in Run {} failed: {}",
                started.call_id,
                started.run_id,
                type(exc).__name__,
            )
            status = (
                "unknown"
                if started.tool.effects == "action" and handler_started
                else "failed"
            )
            output = background_context.observations.merge(
                ToolOutput(
                    phase="completed",
                    unknown=status == "unknown",
                    error=ToolError(
                        code="handler_failed", message="后台任务执行未确认"
                    ),
                )
            )
            await self._complete(
                started,
                status,
                output=output,
                code="effect_unknown" if status == "unknown" else "handler_failed",
            )
        finally:
            close_context(background_context)
            signal = self._finished.get(started.task_id)
            if signal is not None and signal.is_set():
                self._retire(started.task_id)

    async def _complete(
        self,
        started: ToolTaskStarted,
        status: Literal["success", "failed", "unknown", "cancelled", "interrupted"],
        *,
        output: ToolOutput | None = None,
        code: str | None = None,
    ) -> None:
        """Commit the final task fact despite cancellation of its owning waiter."""
        write = asyncio.create_task(
            self._facts.complete_tool_task(
                started,
                status,
                output=output,
                code=code,
            ),
            context=Context(),
        )
        cancelled = False
        while not write.done():
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                cancelled = True
        write.result()
        signal = self._finished.get(started.task_id)
        if signal is not None:
            signal.set()
        if cancelled:
            raise asyncio.CancelledError


__all__ = [
    "BACKGROUND_TASK_TIMEOUT",
    "MAX_BACKGROUND_TASKS",
    "MAX_BACKGROUND_TASKS_PER_RUN",
    "ToolTasks",
]
