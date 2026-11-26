"""Register scheduled-agent-task and background-result tools."""

from apeiria.harness.tasks.agent import AgentTasks, AgentTaskView
from apeiria.harness.tools.authoring import (
    Err,
    Ok,
    ToolContext,
    ToolFailure,
    ToolRegistry,
    ToolResult,
    ToolResultSlice,
    bind,
)
from apeiria.messaging import MessageRef

from .models import (
    CancelAgentTask,
    CancelToolTask,
    ListAgentTasks,
    ReadToolTaskResult,
    ScheduleAgentTask,
    ScheduledTaskList,
    TaskCancellation,
    TaskCancelResult,
    TaskWaitResult,
    WaitToolTask,
)


async def _wait_tool_task(
    arguments: WaitToolTask, context: ToolContext
) -> ToolResult[TaskWaitResult]:
    """Wait until completion, an accepted input, or the requested timeout."""
    state = await context.tool_tasks.wait(arguments.task_id, arguments.timeout)
    return Ok(TaskWaitResult(task_id=arguments.task_id, state=state))


async def _read_tool_task_result(
    arguments: ReadToolTaskResult, context: ToolContext
) -> ToolResult[ToolResultSlice]:
    """Read one bounded serialized result range through the task owner."""
    return Ok(
        await context.tool_tasks.read(
            arguments.task_id, arguments.start, arguments.length
        )
    )


async def _cancel_tool_task(
    arguments: CancelToolTask, context: ToolContext
) -> ToolResult[TaskCancelResult]:
    """Request local cancellation and return whether active work was stopped."""
    cancelled = await context.tool_tasks.cancel(arguments.task_id)
    return Ok(TaskCancelResult(task_id=arguments.task_id, cancelled=cancelled))


async def _task_source(context: ToolContext) -> tuple[MessageRef, str]:
    """Select the latest persisted human trigger and its physical sender."""
    from apeiria.harness.tasks.agent import AgentTaskError

    if not context.inputs or context.tasks:
        raise AgentTaskError("定时任务只能依据当前人类输入创建或管理")
    source = max(context.inputs, key=lambda reference: (reference.seq, reference.id))
    message = await context.messages.read(source)
    if (
        message.direction != "in"
        or message.sender_kind != "user"
        or message.sender_bot_confirmed
        or message.origin.kind not in {"human", "unknown"}
    ):
        raise AgentTaskError("任务管理需要当前人类输入")
    return source, message.sender


async def _schedule_agent_task(
    arguments: ScheduleAgentTask,
    context: ToolContext,
    tasks: AgentTasks,
) -> ToolResult[AgentTaskView]:
    """Persist a bounded future instruction under its human source identity."""
    from apeiria.harness.tasks.agent import AgentTaskError, parse_due_at

    try:
        source, _ = await _task_source(context)
        value = await tasks.create(
            source, parse_due_at(arguments.due_at), arguments.instruction
        )
    except (AgentTaskError, ValueError) as exc:
        return Err(ToolFailure(code="task_rejected", message=str(exc)))
    return Ok(value)


async def _list_agent_tasks(
    _arguments: ListAgentTasks,
    context: ToolContext,
    tasks: AgentTasks,
) -> ToolResult[ScheduledTaskList]:
    """List only scheduled tasks owned by the current human sender."""
    try:
        _, creator = await _task_source(context)
        values = await tasks.list(context.channel.id, creator)
    except ValueError as exc:
        return Err(ToolFailure(code="task_scope", message=str(exc)))
    return Ok(ScheduledTaskList(items=tuple(values)))


async def _cancel_agent_task(
    arguments: CancelAgentTask,
    context: ToolContext,
    tasks: AgentTasks,
) -> ToolResult[TaskCancellation]:
    """Cancel one unstarted task in the current human sender's scope."""
    try:
        _, creator = await _task_source(context)
        cancelled = await tasks.cancel(arguments.task_id, context.channel.id, creator)
    except ValueError as exc:
        return Err(ToolFailure(code="task_scope", message=str(exc)))
    return Ok(TaskCancellation(cancelled=cancelled))


def register(
    registry: ToolRegistry,
    background_registry: ToolRegistry,
    agent_tasks: AgentTasks | None = None,
) -> None:
    """Declare background result tools and optional scheduled-task tools."""
    background_registry.tool(
        "wait_tool_task",
        effects="read",
        repeatable=True,
        description=(
            "Wait for one previously started background task. The wait ends on "
            "completion, an accepted user follow-up, or timeout; ending the wait "
            "does not cancel the task."
        ),
    )(_wait_tool_task)
    background_registry.tool(
        "read_tool_task_result",
        effects="read",
        repeatable=True,
        description=(
            "Read a bounded range from a completed background task owned by this Run."
        ),
    )(_read_tool_task_result)
    background_registry.tool(
        "cancel_tool_task",
        effects="action",
        description=(
            "Request cancellation of one background task owned by this Run and wait "
            "for its local handler to settle."
        ),
    )(_cancel_tool_task)
    if agent_tasks is None:
        return
    registry.tool(
        "schedule_agent_task",
        effects="action",
        review=True,
        description=(
            "Schedule one bounded task for this conversation. Supply an explicit "
            "ISO-8601 due time with UTC offset and a short instruction. The task "
            "will later run through the normal Harness policy and review path."
        ),
    )(bind(_schedule_agent_task, tasks=agent_tasks))
    registry.tool(
        "list_agent_tasks",
        effects="read",
        description="List pending scheduled tasks owned by the current sender.",
    )(bind(_list_agent_tasks, tasks=agent_tasks))
    registry.tool(
        "cancel_agent_task",
        effects="action",
        review=True,
        description="Cancel one pending task owned by the current sender.",
    )(bind(_cancel_agent_task, tasks=agent_tasks))
