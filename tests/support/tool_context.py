"""Build tool contexts and fake ports without a live Harness."""

from typing import TYPE_CHECKING, Any, Literal

from apeiria.harness.tools import BatchResult, Executor, Invocation, ToolOutput
from apeiria.harness.tools.context import CallScope, ContextFactory, ToolCallContext
from apeiria.harness.types import HarnessError

if TYPE_CHECKING:
    from apeiria.harness.tools import AgentRole, ReviewObservation
    from apeiria.harness.tools.authoring import ToolContext
    from apeiria.harness.tools.capabilities import ObservationSink
    from apeiria.harness.tools.ports import ActionMessage
    from apeiria.messaging import (
        Channel,
        MemberDirectory,
        Message,
        MessageRef,
        PokeRequest,
        ReactionRequest,
        ReplyChain,
    )


def _missing(*_args: object, **_kwargs: object) -> None:
    """Reject a capability that the focused test did not provide."""
    raise HarnessError("测试未提供此能力")


class _Messages:
    """Adapt test callbacks to the message port."""

    def __init__(self, bindings: dict[str, Any]) -> None:
        """Retain the current test bindings."""
        self._bindings = bindings

    async def read(self, reference: MessageRef) -> Message:
        """Resolve one message through the test callback."""
        callback = self._bindings.get("read", _missing)
        return await callback(reference)

    async def inspect(self, reference: MessageRef) -> Message:
        """Inspect one message through the test callback."""
        callback = self._bindings.get("inspect", _missing)
        return await callback(reference)

    async def thread(self, reference: MessageRef, max_depth: int) -> ReplyChain:
        """Trace one thread through the test callback."""
        callback = self._bindings.get("thread", _missing)
        return await callback(reference, max_depth)

    async def members(self, channel: Channel) -> MemberDirectory:
        """Read members through the test callback."""
        callback = self._bindings.get("members", _missing)
        return await callback(channel)

    def role_for(self, message: Message) -> AgentRole | None:
        """Resolve one eligible human's role through the test callback."""
        if (
            message.direction != "in"
            or message.sender_kind != "user"
            or message.sender_bot_confirmed
            or message.origin.kind not in {"human", "unknown"}
        ):
            return None
        callback = self._bindings.get("agent_role")
        if callback is None:
            return "user"
        return callback(message.sender)


class _Actions:
    """Adapt test callbacks to the action port."""

    def __init__(self, bindings: dict[str, Any]) -> None:
        """Retain the current test bindings."""
        self._bindings = bindings

    async def send(self, message: ActionMessage) -> ToolOutput:
        """Send through the test callback."""
        callback = self._bindings.get("send")
        if callback is None:
            raise HarnessError("当前执行未提供消息投递能力")
        return await callback(message)

    async def react(self, request: ReactionRequest) -> ToolOutput:
        """React through the test callback."""
        callback = self._bindings.get("react")
        if callback is None:
            raise HarnessError("当前执行未提供表情回应能力")
        return await callback(request)

    async def poke(self, request: PokeRequest) -> ToolOutput:
        """Poke through the test callback."""
        callback = self._bindings.get("poke")
        if callback is None:
            raise HarnessError("当前执行未提供戳一戳能力")
        return await callback(request)


class _Tasks:
    """Adapt test callbacks and the optional background owner."""

    def __init__(self, bindings: dict[str, Any]) -> None:
        """Retain current test bindings."""
        self._bindings = bindings

    async def start(
        self,
        invocation: Invocation,
        handler: object,
        arguments: object,
        context: ToolCallContext,
        review: ReviewObservation | None,
        contexts: ContextFactory,
    ) -> str:
        """Call the configured background callback with explicit task facts."""
        callback = self._bindings.get("start_background")
        if callback is None:
            raise HarnessError("当前执行不能启动后台任务")
        return await callback(invocation, handler, arguments, context, review, contexts)

    async def wait(
        self,
        task_id: str,
        timeout: float,  # noqa: ASYNC109 - fake port.
        yield_event: object | None,
    ) -> Literal["completed", "running"]:
        """Wait through the test callback."""
        del yield_event
        callback = self._bindings.get("wait_background", _missing)
        return await callback(task_id, timeout)

    async def read(self, task_id: str, start: int, length: int):
        """Read through the test callback."""
        callback = self._bindings.get("read_background", _missing)
        return await callback(task_id, start, length)

    async def cancel(self, task_id: str) -> bool:
        """Cancel through the test callback."""
        callback = self._bindings.get("cancel_background", _missing)
        return await callback(task_id)


class _Finish:
    """Adapt a test end-turn callback."""

    def __init__(self, bindings: dict[str, Any]) -> None:
        """Retain the current test bindings."""
        self._bindings = bindings

    async def check(self) -> ToolOutput:
        """Call the test end-turn check when present."""
        callback = self._bindings.get("check_end")
        if callback is None:
            return ToolOutput()
        return await callback()


class _Factory(ContextFactory):
    """Build contexts whose fake ports can be rebound between test steps."""

    def __init__(
        self, bindings: dict[str, Any], effects: Literal["read", "action"]
    ) -> None:
        """Bind the mutable test port set."""
        self.bindings = bindings
        self.effects = effects
        super().__init__(
            _Messages(bindings),
            _Tasks(bindings),
            _Finish(bindings),
            lambda _invocation, _review: _Actions(bindings),
        )

    def for_call(
        self,
        scope: CallScope,
        invocation: Invocation,
        effects: Literal["read", "action"],
        deadline: float,
        review: ReviewObservation | None = None,
        observations: ObservationSink | None = None,
    ) -> ToolCallContext:
        """Build a context and retain its factory for focused test helpers."""
        context = super().for_call(
            scope, invocation, effects, deadline, review, observations
        )
        _FACTORIES[id(context)] = self
        return context

    def rebind(
        self,
        context: ToolCallContext,
        *,
        step_id: str | None = None,
        channel: Channel | None = None,
        **changes: Any,
    ) -> ToolCallContext:
        """Rebuild the context after changing one fake port."""
        self.bindings.update(changes)
        return self.for_call(
            _scope(context, step_id, channel),
            _invocation(context.call_id, self.effects),
            self.effects,
            context.deadline,
        )

    @property
    def task_port(self) -> Any:
        """Return the fake task port used by focused executor tests."""
        return self._tasks


_FACTORIES: dict[int, _Factory] = {}


def _factory_for(context: ToolContext) -> _Factory:
    """Return the focused test factory that assembled a context."""
    if not isinstance(context, ToolCallContext):
        raise TypeError("context requires a test tool context")  # noqa: TRY003
    factory = _FACTORIES.get(id(context))
    if factory is None:
        raise TypeError("context requires a test tool factory")  # noqa: TRY003
    return factory


def _scope(
    context: ToolCallContext,
    step_id: str | None = None,
    channel: Channel | None = None,
) -> CallScope:
    """Project a test context back into its batch identity."""
    return CallScope(
        run_id=context.run_id,
        step_id=(context.step_id or "") if step_id is None else step_id,
        generation=context.generation,
        channel=context.channel if channel is None else channel,
        inputs=context.inputs,
        background=context.background,
        tasks=context.tasks,
    )


def _invocation(call_id: str, effects: Literal["read", "action"]) -> Invocation:
    """Build one inert invocation for a focused test context."""
    return Invocation(
        owner="fixture",
        name="fixture",
        wire_name="fixture",
        version="fixture",
        registration_id="fixture",
        effects=effects,
        call_id=call_id,
        arguments="{}",
    )


def context(  # noqa: PLR0913 - explicit identity fields keep fixtures readable.
    *,
    run_id: str,
    call_id: str,
    channel: Channel,
    inputs: tuple[MessageRef, ...],
    deadline: float,
    generation: int = 0,
    tasks: tuple[Any, ...] = (),
    step_id: str | None = None,
    background: tuple[MessageRef, ...] = (),
    effects: Literal["read", "action"] = "read",
    **bindings: Any,
) -> ToolContext:
    """Bind identity and only the capabilities a focused test needs."""
    factory = _Factory(dict(bindings), effects)
    return factory.for_call(
        CallScope(
            run_id=run_id,
            step_id=step_id or "",
            generation=generation,
            channel=channel,
            inputs=inputs,
            background=background,
            tasks=tasks,
        ),
        _invocation(call_id, effects),
        effects,
        deadline,
    )


def bind(
    context: ToolContext,
    *,
    step_id: str | None = None,
    channel: Channel | None = None,
    **bindings: Any,
) -> ToolContext:
    """Replace test-selected ports while retaining the same call identity."""
    return _factory_for(context).rebind(
        context, step_id=step_id, channel=channel, **bindings
    )


async def start_task(
    manager: Any,
    invocation: Any,
    handler: Any,
    arguments: Any,
    context: ToolContext,
    review: Any = None,
    authorize: Any = None,
) -> str:
    """Start a task with the factory that owns its test context."""
    return await manager.start(
        invocation,
        handler,
        arguments,
        context,
        review,
        _factory_for(context),
        authorize,
    )


async def run_tools(
    tools: Any,
    recorder: Any,
    policy: Any,
    context: ToolContext,
    batch: Any,
    *,
    reviewer: Any = None,
) -> BatchResult:
    """Execute one batch against the factory and scope from a test context."""
    factory = _factory_for(context)
    return await Executor(
        tools,
        recorder,
        policy,
        factory,
        factory.task_port,
        reviewer=reviewer,
    ).execute(batch, _scope(context), context.deadline)


__all__ = [
    "bind",
    "context",
    "run_tools",
    "start_task",
]
