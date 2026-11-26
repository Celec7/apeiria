"""Provide scheduled Agent task commands from an owned native matcher module."""

from datetime import UTC, datetime

from arclet.alconna import Alconna, Args, CommandMeta, MultiVar
from nonebot.adapters import Bot, Event
from nonebot.typing import T_State
from nonebot_plugin_alconna import Match, on_alconna

from apeiria.harness import HarnessError, get_harness
from apeiria.harness.tasks.agent import AgentTaskError, parse_due_at
from apeiria.messaging import MessageError, MessageRef, message_ref
from apeiria.messaging.accessors import get_messages
from apeiria.plugins.commands import NativeInput

MIN_ADD_ARGUMENTS = 2

agent_task = on_alconna(
    Alconna(
        "agent-task",
        Args["action", str, "list"],
        Args["arguments", MultiVar(str, "*"), ()],
        meta=CommandMeta(description="创建、查看或取消定时 Agent 任务"),
    ),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    block=True,
)


async def _actor(reference: MessageRef) -> tuple[int, str]:
    """Resolve command ownership from the persisted human source message."""
    message = await get_messages().resolve(reference)
    if (
        message.direction != "in"
        or message.sender_kind != "user"
        or message.sender_bot_confirmed
        or message.origin.kind not in {"human", "unknown"}
    ):
        raise AgentTaskError("此操作需要当前会话中的人类消息。")
    return message.channel_id, message.sender


@agent_task.handle()
async def manage_agent_tasks(  # noqa: C901 - dispatch the native task verbs.
    bot: Bot,
    event: Event,
    state: T_State,
    action: Match[str],
    arguments: Match[tuple[str, ...]],
) -> None:
    """Manage only the invoking human's tasks in the current conversation."""
    del bot, event
    reference = message_ref(state)
    if reference is None:
        await agent_task.finish("当前消息尚未写入会话记录，无法管理任务。")
    harness = get_harness()
    if not harness.enabled:
        await agent_task.finish("AI 服务当前未启用，不能执行定时 Agent 任务。")
    try:
        channel_id, creator = await _actor(reference)
        values = arguments.result
        operation = action.result.casefold()
        if operation == "add":
            if len(values) < MIN_ADD_ARGUMENTS:
                await agent_task.finish(
                    "用法：agent-task add <含时区的 ISO 时间> <任务内容>"
                )
            value = await harness.create_task(
                reference, parse_due_at(values[0]), " ".join(values[1:])
            )
            await agent_task.finish(
                f"已创建任务 {value.id}，执行时间 {_format_time(value.due_at_ms)} UTC。"
            )
        if operation == "list":
            if values:
                await agent_task.finish("用法：agent-task list")
            values = await harness.list_tasks(channel_id, creator)
            if not values:
                await agent_task.finish("当前会话没有待执行的个人任务。")
            lines = [
                f"{item.id} · {_format_time(item.due_at_ms)} UTC · "
                f"{item.instruction} · {item.state}"
                for item in values
            ]
            await agent_task.finish("当前会话的待执行任务：\n" + "\n".join(lines))
        if operation == "cancel":
            if len(values) != 1:
                await agent_task.finish("用法：agent-task cancel <完整任务 ID>")
            cancelled = await harness.cancel_task(values[0], channel_id, creator)
            if cancelled:
                harness.wake_task_channel(channel_id)
            await agent_task.finish(
                "已请求取消任务；活动 Run 会在安全点撤销其后续权限。"
                if cancelled
                else "任务不存在、不属于你或已经结束。"
            )
        await agent_task.finish(
            "用法：agent-task add <含时区的 ISO 时间> <任务内容>；"
            "agent-task list；agent-task cancel <ID>"
        )
    except (MessageError, AgentTaskError, HarnessError) as exc:
        await agent_task.finish(str(exc))


def _format_time(value: int) -> str:
    """Format an epoch value for explicit UTC command output."""
    return datetime.fromtimestamp(value / 1000, UTC).strftime("%Y-%m-%d %H:%M")
