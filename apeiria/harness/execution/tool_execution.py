"""Bind current authority and owned background work to native tool execution."""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from apeiria.harness.actions.service import (
    ActionDispatcher,
    ExecutionScope,
    SendCall,
)
from apeiria.harness.facts.runs import Runs
from apeiria.harness.facts.steps import StepFacts
from apeiria.harness.facts.tasks import ToolTaskFacts
from apeiria.harness.facts.validation import validate
from apeiria.harness.ports import SuperuserAuthority
from apeiria.harness.tasks.tool import ToolTasks
from apeiria.harness.tools.authoring import ToolContext
from apeiria.harness.tools.context import CallScope, ContextFactory, ToolCallContext
from apeiria.harness.tools.definitions import BackgroundHandler, Batch, Tools
from apeiria.harness.tools.executor import Executor, Policy, Reviewer
from apeiria.harness.types import (
    BatchResult,
    HarnessError,
    Invocation,
    ReviewObservation,
    StepStarted,
    ToolError,
    ToolOutput,
)
from apeiria.messaging import (
    Channel,
    FormattedMarkdown,
    MemberDirectory,
    Message,
    MessageDraft,
    MessageError,
    MessageRef,
    MessageService,
    PokeRequest,
    ReactionRequest,
    ReplyChain,
)
from apeiria.platforms import PlatformIdentity

if TYPE_CHECKING:
    from apeiria.harness.tasks.agent import AgentTasks


class _MessagePort:
    """Adapt the messaging owner to the narrow capability port."""

    def __init__(
        self,
        messages: MessageService,
        channel: Channel,
        is_superuser: Callable[[str, str], bool],
    ) -> None:
        """Bind current channel authority and the messaging member snapshot."""
        self._messages = messages
        self._channel = channel
        self._is_superuser = is_superuser

    async def read(self, reference: MessageRef) -> Message:
        """Resolve one current-conversation reference."""
        return await self._messages.resolve(reference)

    async def inspect(self, reference: MessageRef) -> Message:
        """Inspect current-scope facts and invalidation state."""
        return await self._messages.inspect(reference)

    async def thread(self, reference: MessageRef, max_depth: int) -> ReplyChain:
        """Trace bounded reply ancestors."""
        return await self._messages.reply_chain(reference, max_depth=max_depth)

    async def members(self, channel: Channel) -> MemberDirectory:
        """Read the current group's bounded snapshot through its owner."""
        return await self._messages.members(channel)

    def role_for(self, message: Message) -> Literal["user", "superuser"] | None:
        """Resolve one eligible current-channel human's Agent role."""
        if (
            message.channel_id != self._channel.id
            or message.direction != "in"
            or message.sender_kind != "user"
            or message.sender_bot_confirmed
            or message.origin.kind not in {"human", "unknown"}
        ):
            return None
        return (
            "superuser"
            if self._is_superuser(message.sender, self._channel.platform)
            else "user"
        )


class _ActionPort:
    """Bind one reviewed call to the shared action dispatcher."""

    def __init__(
        self,
        actions: ActionDispatcher,
        scope: ExecutionScope,
        step: StepStarted,
        channel: Channel,
        call_id: str,
        review: ReviewObservation | None,
        validate_run: Callable[..., Awaitable[int | None]],
    ) -> None:
        """Bind immutable call and delivery facts."""
        self._actions = actions
        self._scope = scope
        self._step = step
        self._channel = channel
        self._call_id = call_id
        self._review = review
        self._validate = validate_run

    async def send(self, message: MessageDraft | FormattedMarkdown | str) -> ToolOutput:
        """Send one message through the shared reviewed action boundary."""
        return await self._actions.send(
            self._scope,
            self._step,
            self._channel,
            SendCall(
                call_id=self._call_id,
                message=message,
                review=self._review,
            ),
            self._validate,
        )

    async def react(self, request: ReactionRequest) -> ToolOutput:
        """Apply one reaction through the shared action boundary."""
        return await self._actions.react(
            self._scope, self._channel, self._call_id, request, self._validate
        )

    async def poke(self, request: PokeRequest) -> ToolOutput:
        """Apply one poke through the shared action boundary."""
        return await self._actions.poke(
            self._scope, self._channel, self._call_id, request, self._validate
        )


class _FinishPort:
    """Expose the core end-turn check to the reserved control only."""

    def __init__(self, check_end: Callable[[], Awaitable[ToolOutput]]) -> None:
        """Bind the current step's pending-work check."""
        self._check_end = check_end

    async def check(self) -> ToolOutput:
        """Refuse completion while background work remains unsettled."""
        return await self._check_end()


class _BackgroundPort:
    """Bind background admission and task operations to one model step."""

    def __init__(
        self,
        tasks: ToolTasks,
        tools: Tools,
        policy: Callable[..., Awaitable[Literal["allow", "deny", "review"]]],
        scope: ExecutionScope,
        yield_event: asyncio.Event | None,
    ) -> None:
        """Bind the Run-owned task set and current policy."""
        self._tasks = tasks
        self._tools = tools
        self._policy = policy
        self._scope = scope
        self._yield_event = yield_event

    async def start(
        self,
        invocation: Invocation,
        handler: BackgroundHandler,
        arguments: BaseModel,
        context: ToolCallContext,
        review: ReviewObservation | None,
        contexts: ContextFactory,
    ) -> str:
        """Recheck authority before acceptance and again before handler entry."""
        if not self._tools.current(invocation):
            raise HarnessError("后台工具注册已经变化，未启动")
        if await self._policy(invocation, context) != "allow":
            raise HarnessError("后台工具当前授权已失效，未启动")

        async def authorize(current: ToolContext) -> bool:
            """Apply current source, role and plugin policy before external work."""
            if not self._tools.current(invocation):
                return False
            return await self._policy(invocation, current, check_run=False) == "allow"

        return await self._tasks.start(
            invocation,
            handler,
            arguments,
            context,
            review,
            contexts,
            authorize if invocation.effects == "action" else None,
        )

    async def wait(
        self,
        task_id: str,
        timeout: float,  # noqa: ASYNC109 - bounded tool parameter.
        yield_event: object | None,
    ) -> Literal["completed", "running"]:
        """Release a wait on completion or the worker's next safe point."""
        del yield_event
        return await self._tasks.wait(
            self._scope.run.id, task_id, timeout, self._yield_event
        )

    async def read(self, task_id: str, start: int, length: int):
        """Read only material connected to this Run's exact task identity."""
        return await self._tasks.read(self._scope.run.id, task_id, start, length)

    async def cancel(self, task_id: str) -> bool:
        """Cancel only this Run's task and wait for its durable completion."""
        return await self._tasks.cancel(self._scope.run.id, task_id)


class ToolExecution:
    """Own background tool state and bind each batch to fresh execution checks."""

    def __init__(  # noqa: PLR0913 - explicit tool capability owners.
        self,
        runs: Runs,
        steps: StepFacts,
        tasks: ToolTaskFacts,
        messages: MessageService,
        tools: Tools,
        actions: ActionDispatcher,
        *,
        policy: Policy,
        superusers: SuperuserAuthority | None = None,
        reviewer: Reviewer | None = None,
        agent_tasks: AgentTasks | None = None,
    ) -> None:
        """Bind existing owners and create the application's one background task set."""
        self._runs = runs
        self._steps = steps
        self._tasks = tasks
        self._messages = messages
        self._tools = tools
        self._actions = actions
        self._policy = policy
        self._superusers = superusers
        self._reviewer = reviewer
        self._agent_tasks = agent_tasks
        self.tasks = ToolTasks(tasks)
        self._valid = partial(validate, runs, messages)

    async def execute(  # noqa: C901 - recheck scoped authority.
        self,
        scope: ExecutionScope,
        step: StepStarted,
        channel: Channel,
        batch: Batch,
        deadline: float,
        yield_event: asyncio.Event | None,
    ) -> BatchResult:
        """Bind source checks and delivery to one captured model step."""

        async def policy(
            invocation: Invocation,
            context: ToolContext,
            *,
            check_run: bool = True,
        ) -> Literal["allow", "deny", "review"]:
            """Validate current inputs before delegating effect authorization."""
            if invocation.required_role == "superuser":
                authority = (
                    *context.inputs,
                    *(task.source for task in context.tasks),
                )
                if self._superusers is None or not authority:
                    return "deny"
                try:
                    sources = tuple(
                        [
                            await context.messages.read(reference)
                            for reference in authority
                        ]
                    )
                except MessageError:
                    return "deny"
                if any(
                    message.direction != "in"
                    or message.sender_kind != "user"
                    or message.sender_bot_confirmed
                    or message.origin.kind not in {"human", "unknown"}
                    or not self.is_superuser(message.sender, context.channel.platform)
                    for message in sources
                ):
                    return "deny"
            if invocation.effects == "action":
                if check_run:
                    await self._valid(scope.run, scope.context_sources)
                if self._agent_tasks is not None and scope.run.tasks:
                    active = await self._agent_tasks.active_for_run(scope.run.id)
                    if {task.id for task in active} != {
                        task.id for task in context.tasks
                    }:
                        return "deny"
                    if not scope.run.inputs and not active:
                        return "deny"
            return await self._policy(invocation, context)

        async def check_end() -> ToolOutput:
            """Refuse normal completion until task work and result delivery settle."""
            pending = [
                {"task_id": task.task_id, "state": task.status}
                for task in await self._tasks.background_tasks(scope.run.id)
                if task.status == "running"
                or (
                    task.status in {"success", "failed", "unknown"}
                    and task.consumed_by_step is None
                )
            ]
            if pending:
                return ToolOutput(
                    phase="not_started",
                    data={"tasks": pending},
                    error=ToolError(
                        code="background_pending",
                        message="后台任务仍在运行或结果尚未回注；请等待、取消或处理结果后再结束",
                    ),
                )
            return ToolOutput()

        active_tasks = (
            await self._agent_tasks.active_for_run(scope.run.id)
            if self._agent_tasks is not None
            else scope.run.tasks
        )
        current = {reference.id for reference in scope.run.inputs}
        background = {
            reference.id: reference
            for reference in (
                *scope.context_sources,
                *(task.source for task in active_tasks),
            )
            if reference.id not in current
        }
        call_scope = CallScope(
            run_id=scope.run.id,
            step_id=step.step_id,
            generation=scope.run.context.generation,
            channel=channel,
            inputs=scope.run.inputs,
            background=tuple(background.values()),
            tasks=active_tasks,
        )
        message_port = _MessagePort(
            self._messages,
            channel,
            self.is_superuser,
        )

        def action_factory(
            invocation: Invocation, review: ReviewObservation | None
        ) -> _ActionPort:
            """Bind one call to the shared action dispatcher and exact review."""
            return _ActionPort(
                self._actions,
                scope,
                step,
                channel,
                invocation.call_id,
                review,
                self._valid,
            )

        background_port = _BackgroundPort(
            self.tasks, self._tools, policy, scope, yield_event
        )
        contexts = ContextFactory(
            message_port,
            background_port,
            _FinishPort(check_end),
            action_factory,
        )
        return await Executor(
            self._tools,
            self._steps.tools(step),
            policy,
            contexts,
            background_port,
            reviewer=self._reviewer,
        ).execute(batch, call_scope, deadline)

    def is_superuser(self, sender: str, platform: str) -> bool:
        """Check the physical sender against the shared authority snapshot."""
        if self._superusers is None:
            return False
        try:
            return self._superusers.allows(PlatformIdentity(platform, sender))
        except ValueError:
            return False
