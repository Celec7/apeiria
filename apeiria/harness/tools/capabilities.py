"""Implement fixed tool capabilities over narrow ports and a call lease."""

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from apeiria.harness.types import (
    Feedback,
    HarnessError,
    ToolOutput,
    delivery_receipt,
    interaction_receipt,
)

if TYPE_CHECKING:
    from pydantic import JsonValue

    from apeiria.harness.types import (
        AgentRole,
        DeliveryReceipt,
        InteractionReceipt,
        TaskWaitStatus,
        ToolResult,
        ToolResultSlice,
    )
    from apeiria.messaging import (
        Channel,
        MemberDirectory,
        Message,
        MessageRef,
        PokeRequest,
        ReactionRequest,
        ReplyChain,
    )

    from .authoring import DeliveryObservation, ToolObservation
    from .ports import ActionMessage, ActionPort, MessagePort, TaskPort

MAX_OBSERVATION_KIND = 128
_SAFE_KIND = frozenset("._:-")


class ExecutionGuard:
    """Own the deadline, cancellation signal and read/action lease for one call."""

    __slots__ = ("_cancelled", "_closed", "_deadline", "_effects")

    def __init__(
        self,
        deadline: float,
        effects: Literal["read", "action"],
        *,
        cancelled: asyncio.Event | None = None,
    ) -> None:
        """Bind one deadline and the declaration's permitted effect class."""
        self._deadline = deadline
        self._effects = effects
        self._cancelled = cancelled or asyncio.Event()
        self._closed = False

    @property
    def deadline(self) -> float:
        """Return the monotonic deadline shared by this call."""
        return self._deadline

    @property
    def cancelled(self) -> asyncio.Event:
        """Return the cooperative cancellation signal."""
        return self._cancelled

    @property
    def effects(self) -> Literal["read", "action"]:
        """Return the declaration's effect class."""
        return self._effects

    def close(self) -> None:
        """Reject every later capability use after settlement."""
        self._closed = True

    def check(self) -> None:
        """Reject a closed, cancelled or expired execution."""
        if self._closed:
            raise HarnessError("工具执行已经结算，不能继续使用上下文")
        if self._cancelled.is_set():
            raise asyncio.CancelledError
        if time.monotonic() >= self._deadline:
            raise TimeoutError

    def require_action(self) -> None:
        """Reject an external action from a read-only declaration."""
        self.check()
        if self._effects != "action":
            raise HarnessError("只读工具不能执行外部动作")


class ObservationSink:
    """Collect one call's observations and reject writes after settlement."""

    __slots__ = ("_closed", "_effects", "_feedback", "_owner", "_unknown")

    def __init__(self, owner: str) -> None:
        """Bind the declaration owner that scopes observation kinds."""
        self._owner = owner
        self._feedback: list[Feedback] = []
        self._effects: list[dict[str, JsonValue]] = []
        self._unknown = False
        self._closed = False

    @property
    def owner(self) -> str:
        """Return the declaring owner whose namespace scopes observation kinds."""
        return self._owner

    @property
    def closed(self) -> bool:
        """Report whether the sink has been settled."""
        return self._closed

    def close(self) -> None:
        """Reject every later observation write."""
        self._closed = True

    def effect(self, effect: ToolObservation) -> None:
        """Retain one owner-scoped external effect."""
        self._ensure_open()
        self._effects.append({"kind": effect.kind, **dict(effect.data)})

    def feedback(self, feedback: DeliveryObservation) -> None:
        """Retain one platform delivery observation after validating its kind."""
        self._ensure_open()
        if not _safe_kind(feedback.kind):
            reason = "投递观察类型必须是 1 到 128 个安全字符"
            raise ValueError(reason)
        self._feedback.append(
            Feedback(
                delivery=feedback.delivery,
                message=feedback.message,
                kind=feedback.kind,
            )
        )

    def unknown(self) -> None:
        """Mark the effect as unconfirmed without changing business status."""
        self._ensure_open()
        self._unknown = True

    def add(self, output: ToolOutput) -> None:
        """Retain output produced by a controlled port before handler return."""
        self._ensure_open()
        self._feedback.extend(output.feedback)
        self._effects.extend(output.effects)
        self._unknown = self._unknown or output.unknown

    def merge(self, output: ToolOutput) -> ToolOutput:
        """Attach observed effects to one settlement without duplicating entries."""
        if not self._feedback and not self._effects and not self._unknown:
            return output
        feedback = list(output.feedback)
        seen_feedback = {_feedback_key(item) for item in feedback}
        for item in self._feedback:
            key = _feedback_key(item)
            if key not in seen_feedback:
                feedback.append(item)
                seen_feedback.add(key)
        effects = list(output.effects)
        seen_effects = {
            json.dumps(item, sort_keys=True, ensure_ascii=False) for item in effects
        }
        for effect in self._effects:
            key = json.dumps(effect, sort_keys=True, ensure_ascii=False)
            if key not in seen_effects:
                effects.append(effect)
                seen_effects.add(key)
        data = output.model_dump(mode="python")
        data.pop("status", None)
        data["feedback"] = tuple(feedback)
        data["effects"] = tuple(effects)
        data["unknown"] = (
            output.unknown
            or self._unknown
            or any(item.delivery == "unknown" for item in feedback)
        )
        return ToolOutput.model_validate(data)

    def _ensure_open(self) -> None:
        """Reject a write after settlement."""
        if self._closed:
            raise HarnessError("工具观察已经结算，不能继续写入")


def _safe_kind(kind: object) -> bool:
    """Validate a bounded, logging-safe observation kind."""
    return (
        isinstance(kind, str)
        and 1 <= len(kind) <= MAX_OBSERVATION_KIND
        and all(character.isalnum() or character in _SAFE_KIND for character in kind)
    )


def _feedback_key(item: Feedback) -> tuple[str, str, str | None]:
    """Identify one platform observation without relying on model hashability."""
    message = None if item.message is None else item.message.model_dump_json()
    return item.delivery, item.kind, message


class _UnavailableActionPort:
    """Reject actions from contexts that do not grant an action lease."""

    async def send(self, message: ActionMessage) -> ToolOutput:
        """Reject a send."""
        del message
        raise HarnessError("当前执行未提供消息投递能力")

    async def react(self, request: ReactionRequest) -> ToolOutput:
        """Reject a reaction."""
        del request
        raise HarnessError("当前执行未提供表情回应能力")

    async def poke(self, request: PokeRequest) -> ToolOutput:
        """Reject a poke."""
        del request
        raise HarnessError("当前执行未提供戳一戳能力")


class _UnavailableTaskPort:
    """Reject background-task operations from a detached context."""

    async def start(self, *_args: object, **_kwargs: object) -> str:
        """Reject task admission."""
        raise HarnessError("当前执行不能启动后台任务")

    async def wait(self, *_args: object, **_kwargs: object) -> TaskWaitStatus:
        """Reject task waiting."""
        raise HarnessError("当前执行不能等待后台任务")

    async def read(self, *_args: object, **_kwargs: object) -> ToolResultSlice:
        """Reject task result reads."""
        raise HarnessError("当前执行不能读取后台任务结果")

    async def cancel(self, *_args: object, **_kwargs: object) -> bool:
        """Reject task cancellation."""
        raise HarnessError("当前执行不能取消后台任务")


@dataclass(frozen=True, slots=True)
class ScopedMessages:
    """Expose scoped reads and the controlled current-conversation send."""

    _guard: ExecutionGuard = field(repr=False)
    _port: MessagePort = field(repr=False)
    _actions: ActionPort = field(repr=False)
    _observations: ObservationSink = field(repr=False)
    _channel: Channel = field(repr=False)

    async def read(self, reference: MessageRef) -> Message:
        """Resolve a current-conversation reference through its fact owner."""
        self._guard.check()
        self._require_channel(reference)
        return await self._port.read(reference)

    async def inspect(self, reference: MessageRef) -> Message:
        """Inspect current-scope facts and invalidation state for a reference."""
        self._guard.check()
        self._require_channel(reference)
        return await self._port.inspect(reference)

    async def thread(self, reference: MessageRef, max_depth: int = 3) -> ReplyChain:
        """Trace bounded reply ancestors through the current conversation owner."""
        self._guard.check()
        self._require_channel(reference)
        return await self._port.thread(reference, max_depth)

    async def members(self) -> MemberDirectory:
        """Query the current group's bounded native member directory."""
        self._guard.check()
        if self._channel.kind != "group":
            raise HarnessError("当前会话不支持群成员查询")
        return await self._port.members(self._channel)

    def role_for(self, message: Message) -> AgentRole | None:
        """Resolve an eligible current-channel human's Agent role."""
        self._guard.check()
        if message.channel_id != self._channel.id:
            return None
        return self._port.role_for(message)

    async def send(self, message: ActionMessage) -> ToolResult[DeliveryReceipt]:
        """Send one visible message through the reviewed action boundary."""
        self._guard.require_action()
        output = await self._actions.send(message)
        self._observations.add(output)
        return delivery_receipt(output)

    def _require_channel(self, reference: MessageRef) -> None:
        """Reject a reference outside this execution's channel."""
        if reference.channel_id != self._channel.id:
            raise HarnessError("工具无法读取此会话范围以外的消息")


@dataclass(frozen=True, slots=True)
class ScopedInteractions:
    """Expose controlled reactions and pokes in the current conversation."""

    _guard: ExecutionGuard = field(repr=False)
    _actions: ActionPort = field(repr=False)
    _observations: ObservationSink = field(repr=False)

    async def react(self, request: ReactionRequest) -> ToolResult[InteractionReceipt]:
        """Apply one reaction only when the declaration permits an action."""
        self._guard.require_action()
        output = await self._actions.react(request)
        self._observations.add(output)
        return interaction_receipt(output)

    async def poke(self, request: PokeRequest) -> ToolResult[InteractionReceipt]:
        """Apply one poke only when the declaration permits an action."""
        self._guard.require_action()
        output = await self._actions.poke(request)
        self._observations.add(output)
        return interaction_receipt(output)


@dataclass(frozen=True, slots=True)
class ScopedToolTasks:
    """Expose bounded reads and cancellation for tasks owned by the current Run."""

    _guard: ExecutionGuard = field(repr=False)
    _port: TaskPort = field(repr=False)

    async def wait(
        self,
        task_id: str,
        timeout: float,  # noqa: ASYNC109 - bounded tool parameter.
    ) -> Literal["completed", "running"]:
        """Wait for completion or the next accepted input without cancelling."""
        self._guard.check()
        return await self._port.wait(task_id, timeout, None)

    async def read(self, task_id: str, start: int, length: int) -> ToolResultSlice:
        """Read a bounded range from a task result owned by this Run."""
        self._guard.check()
        return await self._port.read(task_id, start, length)

    async def cancel(self, task_id: str) -> bool:
        """Cancel one exact task owned by this Run and wait for local settlement."""
        self._guard.require_action()
        return await self._port.cancel(task_id)


__all__ = [
    "ExecutionGuard",
    "ObservationSink",
    "ScopedInteractions",
    "ScopedMessages",
    "ScopedToolTasks",
    "UnavailableActionPort",
    "UnavailableTaskPort",
]

UnavailableActionPort = _UnavailableActionPort
UnavailableTaskPort = _UnavailableTaskPort
