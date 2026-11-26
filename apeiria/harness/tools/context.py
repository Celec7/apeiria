"""Construct one tool call's identity and fixed capability bundle."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from apeiria.harness.types import HarnessError, Invocation, ReviewObservation

from .capabilities import (
    ExecutionGuard,
    ObservationSink,
    ScopedInteractions,
    ScopedMessages,
    ScopedToolTasks,
    UnavailableActionPort,
    UnavailableTaskPort,
)
from .ports import ActionPort

if TYPE_CHECKING:
    from apeiria.harness.types import ScheduledTask, ToolOutput
    from apeiria.messaging import Channel, MessageRef

    from .authoring import ConfirmedNotice, Notice
    from .ports import FinishPort, MessagePort, TaskPort

ActionFactory = Callable[[Invocation, ReviewObservation | None], ActionPort]


@dataclass(frozen=True, slots=True)
class CallScope:
    """Carry the batch identity shared by each call in one model step."""

    run_id: str
    step_id: str
    generation: int
    channel: Channel
    inputs: tuple[MessageRef, ...]
    background: tuple[MessageRef, ...]
    tasks: tuple[ScheduledTask, ...]


class _UnavailableFinishPort:
    """Reject an end-turn check from a call that cannot finish the Run."""

    async def check(self) -> ToolOutput:
        """Reject a finish check outside the model step boundary."""
        raise HarnessError("当前执行不能结束本轮")


@dataclass(frozen=True, slots=True)
class ToolCallContext:
    """Bind one call's immutable identity to its fixed capabilities."""

    run_id: str
    call_id: str
    step_id: str | None
    generation: int
    channel: Channel
    inputs: tuple[MessageRef, ...]
    background: tuple[MessageRef, ...]
    tasks: tuple[ScheduledTask, ...]
    messages: ScopedMessages
    interactions: ScopedInteractions
    tool_tasks: ScopedToolTasks
    observations: ObservationSink
    _guard: ExecutionGuard = field(repr=False)
    _finish: FinishPort = field(repr=False)
    pending_notice: Notice | None = None
    confirmed_notice: ConfirmedNotice | None = None

    @property
    def deadline(self) -> float:
        """Return the call deadline owned by the guard."""
        return self._guard.deadline

    @property
    def cancelled(self) -> asyncio.Event:
        """Return the cooperative cancellation signal owned by the guard."""
        return self._guard.cancelled

    def check(self) -> None:
        """Reject a closed, cancelled or expired execution."""
        self._guard.check()


class ContextFactory:
    """Assemble capabilities and contexts without owning policy or lifecycle."""

    def __init__(
        self,
        messages: MessagePort,
        tasks: TaskPort,
        finish: FinishPort,
        action: ActionFactory,
    ) -> None:
        """Bind shared ports and the per-call action factory."""
        self._messages = messages
        self._tasks = tasks
        self._finish = finish
        self._action = action

    def for_call(
        self,
        scope: CallScope,
        invocation: Invocation,
        effects: Literal["read", "action"],
        deadline: float,
        review: ReviewObservation | None = None,
        observations: ObservationSink | None = None,
    ) -> ToolCallContext:
        """Build one fresh call context from explicit call-level facts."""
        guard = ExecutionGuard(deadline, effects)
        sink = observations or ObservationSink(invocation.owner)
        return self._build(
            scope,
            invocation.call_id,
            guard,
            sink,
            self._action(invocation, review),
            self._tasks,
            self._finish,
        )

    def for_background(
        self,
        invocation: Invocation,
        scope: CallScope,
        effects: Literal["read", "action"],
        deadline: float,
    ) -> ToolCallContext:
        """Build a detached context with independent guard and observations."""
        guard = ExecutionGuard(deadline, effects)
        return self._build(
            scope,
            invocation.call_id,
            guard,
            ObservationSink(invocation.owner),
            UnavailableActionPort(),
            UnavailableTaskPort(),
            _UnavailableFinishPort(),
        )

    def _build(
        self,
        scope: CallScope,
        call_id: str,
        guard: ExecutionGuard,
        sink: ObservationSink,
        action: ActionPort,
        tasks: TaskPort,
        finish: FinishPort,
    ) -> ToolCallContext:
        """Wire one context; this method performs no policy or business decisions."""
        return ToolCallContext(
            run_id=scope.run_id,
            call_id=call_id,
            step_id=scope.step_id or None,
            generation=scope.generation,
            channel=scope.channel,
            inputs=scope.inputs,
            background=scope.background,
            tasks=scope.tasks,
            messages=ScopedMessages(guard, self._messages, action, sink, scope.channel),
            interactions=ScopedInteractions(guard, action, sink),
            tool_tasks=ScopedToolTasks(guard, tasks),
            observations=sink,
            _guard=guard,
            _finish=finish,
        )


def close_context(context: object) -> None:
    """Settle one internal call's guard and observation sink."""
    if not isinstance(context, ToolCallContext):
        raise HarnessError("当前执行缺少可结算的工具上下文")
    context._guard.close()
    context.observations.close()


def pending_notice(context: object) -> Notice | None:
    """Read the exact notice from a Harness-owned review context."""
    return context.pending_notice if isinstance(context, ToolCallContext) else None


def finish_port(context: object) -> FinishPort:
    """Return the trusted finish port from an internal tool context."""
    if not isinstance(context, ToolCallContext):
        raise HarnessError("当前执行未提供结束端口")
    return context._finish


__all__ = [
    "ActionFactory",
    "CallScope",
    "ContextFactory",
    "ToolCallContext",
    "close_context",
    "finish_port",
]
