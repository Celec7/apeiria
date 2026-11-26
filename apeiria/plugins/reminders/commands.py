"""Provide fixed-reminder commands from an owned native matcher module."""

from datetime import UTC, datetime

from arclet.alconna import Alconna, Args, CommandMeta, MultiVar
from nonebot.adapters import Bot, Event
from nonebot.typing import T_State
from nonebot_plugin_alconna import Match, on_alconna

from apeiria.messaging import MessageError, MessageRef, message_ref
from apeiria.messaging.accessors import get_messages
from apeiria.plugins.commands import NativeInput
from apeiria.reminders import ReminderError, get_reminders, parse_due_at

MIN_ADD_ARGUMENTS = 2

remind = on_alconna(
    Alconna(
        "remind",
        Args["action", str, "list"],
        Args["arguments", MultiVar(str, "*"), ()],
        meta=CommandMeta(description="创建、查看或取消固定提醒"),
    ),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    block=True,
)


async def _actor(reference: MessageRef) -> tuple[int, str]:
    """Resolve the actual persisted actor and conversation for this command."""
    message = await get_messages().resolve(reference)
    if (
        message.direction != "in"
        or message.sender_kind != "user"
        or message.origin.kind not in {"human", "unknown"}
    ):
        raise ReminderError("此操作需要当前会话中的人类消息。")
    return message.channel_id, message.sender


@remind.handle()
async def manage_reminders(
    bot: Bot,
    event: Event,
    state: T_State,
    action: Match[str],
    arguments: Match[tuple[str, ...]],
) -> None:
    """Manage only the invoking human's reminders in the current conversation."""
    del bot, event
    reference = message_ref(state)
    if reference is None:
        await remind.finish("当前消息尚未写入会话记录，无法管理提醒。")
    try:
        channel_id, creator = await _actor(reference)
        values = arguments.result
        operation = action.result.casefold()
        if operation == "add":
            if len(values) < MIN_ADD_ARGUMENTS:
                await remind.finish("用法：remind add <含时区的 ISO 时间> <提醒内容>")
            due_at_ms = parse_due_at(values[0])
            value = await get_reminders().create(
                reference, due_at_ms, " ".join(values[1:])
            )
            await remind.finish(
                f"已创建提醒 {value.id}，执行时间 {_format_time(value.due_at_ms)} UTC。"
            )
        if operation == "list":
            if values:
                await remind.finish("用法：remind list")
            reminders = await get_reminders().list(channel_id, creator)
            if not reminders:
                await remind.finish("当前会话没有待执行的个人提醒。")
            lines = [
                f"{item.id} · {_format_time(item.due_at_ms)} UTC · {item.text}"
                for item in reminders
            ]
            await remind.finish("当前会话的待执行提醒：\n" + "\n".join(lines))
        if operation == "cancel":
            if len(values) != 1:
                await remind.finish("用法：remind cancel <完整提醒 ID>")
            cancelled = await get_reminders().cancel(values[0], channel_id, creator)
            await remind.finish(
                "已取消提醒。" if cancelled else "提醒不存在、已开始或不属于你。"
            )
        await remind.finish(
            "用法：remind add <含时区的 ISO 时间> <内容>；"
            "remind list；remind cancel <ID>"
        )
    except (MessageError, ReminderError) as exc:
        await remind.finish(str(exc))


def _format_time(value: int) -> str:
    """Format an epoch value for explicit UTC command output."""
    return datetime.fromtimestamp(value / 1000, UTC).strftime("%Y-%m-%d %H:%M")
