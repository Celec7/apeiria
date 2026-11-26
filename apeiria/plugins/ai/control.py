"""Expose native conversation and persona controls through Alconna matchers."""

from arclet.alconna import Alconna, Args, CommandMeta, MultiVar
from nonebot.adapters import Bot, Event
from nonebot.permission import SUPERUSER
from nonebot.typing import T_State
from nonebot_plugin_alconna import Match, on_alconna

from apeiria.harness import HarnessError, PersonaAmbiguousError, get_harness
from apeiria.messaging import MessageRef, message_ref
from apeiria.plugins.commands import NativeInput

persona = on_alconna(
    Alconna(
        "persona",
        Args["query", MultiVar(str, "*"), ()],
        meta=CommandMeta(description="查看或切换当前会话人格"),
    ),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    block=True,
)

reset = on_alconna(
    Alconna(
        "reset",
        Args["arguments", MultiVar(str, "*"), ()],
        meta=CommandMeta(description="清空当前会话的 AI 上下文"),
    ),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    block=True,
)

compact = on_alconna(
    Alconna(
        "compact",
        Args["arguments", MultiVar(str, "*"), ()],
        meta=CommandMeta(description="压缩当前会话的 AI 上下文"),
    ),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    block=True,
)

stop = on_alconna(
    Alconna(
        "stop",
        Args["arguments", MultiVar(str, "*"), ()],
        meta=CommandMeta(description="停止当前会话的 AI 处理"),
    ),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    block=True,
)


async def _reference(state: T_State) -> MessageRef:
    """Require the current command to have a committed Messaging identity."""
    reference = message_ref(state)
    if reference is None:
        raise HarnessError("当前消息尚未写入会话记录，无法执行此操作。")
    return reference


@persona.handle()
async def manage_persona(
    bot: Bot,
    event: Event,
    state: T_State,
    query: Match[tuple[str, ...]],
) -> None:
    """Read the current selection or apply one administrator-controlled binding."""
    harness = get_harness()
    selector = " ".join(query.result).strip()
    reference = message_ref(state)
    channel_id = reference.channel_id if reference is not None else None
    if selector.casefold() == "list":
        values = await harness.list_personas(limit=100)
        current = (
            await harness.persona_state(channel_id) if channel_id is not None else None
        )
        lines = ["可选人格："]
        for value in values:
            marker = " ✓" if current and current.persona.id == value.id else ""
            lines.append(f"{value.title}{marker} · {value.id}")
        await persona.finish("\n".join(lines))
    if not selector:
        if channel_id is None:
            await persona.finish("当前消息尚未写入会话记录，无法读取会话人格。")
        current = await harness.persona_state(channel_id)
        status = "跟随默认" if current.follows_default else "本会话固定"
        await persona.finish(f"当前人格：{current.persona.title}（{status}）")
    if not await SUPERUSER(bot, event):
        await persona.finish("切换人格需要超级用户权限。")
    if channel_id is None:
        await persona.finish("当前消息尚未写入会话记录，无法切换人格。")
    try:
        if selector.casefold() == "reset":
            changed = await harness.choose_persona(await _reference(state), None)
            message = "已恢复跟随默认人格。" if changed else "当前已跟随默认人格。"
        else:
            selected = await harness.resolve_persona(selector)
            changed = await harness.choose_persona(await _reference(state), selected.id)
            message = (
                f"当前会话已切换为「{selected.title}」。"
                if changed
                else f"当前会话已使用「{selected.title}」。"
            )
    except PersonaAmbiguousError as exc:
        await persona.finish(str(exc))
    except HarnessError as exc:
        await persona.finish(str(exc))
    await persona.finish(message)


@reset.handle()
async def reset_context(
    bot: Bot, event: Event, state: T_State, arguments: Match[tuple[str, ...]]
) -> None:
    """Clear active session history without deleting Messaging facts or persona."""
    if arguments.result:
        await reset.finish("用法：reset（不接受参数）。")
    if not await SUPERUSER(bot, event):
        await reset.finish("清空会话上下文需要超级用户权限。")
    harness = get_harness()
    try:
        reference = await _reference(state)
        changed = await harness.reset_context(reference)
    except HarnessError as exc:
        await reset.finish(str(exc))
    if not changed:
        await reset.finish("本会话不支持 reset。")
    await reset.finish("已清空本会话 AI 上下文。")


@compact.handle()
async def compact_context(
    bot: Bot,
    event: Event,
    state: T_State,
    arguments: Match[tuple[str, ...]],
) -> None:
    """Compact the settled session context after current channel work finishes."""
    if arguments.result:
        await compact.finish("用法：compact（不接受参数）。")
    if not await SUPERUSER(bot, event):
        await compact.finish("压缩会话上下文需要超级用户权限。")
    harness = get_harness()
    try:
        changed = await harness.compact_context(await _reference(state))
    except HarnessError as exc:
        await compact.finish(str(exc))
    if changed == "not_needed":
        await compact.finish("本会话没有可压缩的会话式上下文。")
    if changed == "summarized":
        await compact.finish("已压缩本会话 AI 上下文；聊天记录保持不变。")
    await compact.finish("上下文已安全收束；没有生成摘要，原有轮次已保留。")


@stop.handle()
async def stop_context(
    bot: Bot, event: Event, state: T_State, arguments: Match[tuple[str, ...]]
) -> None:
    """Stop one channel's active processing after native owner authorization."""
    if arguments.result:
        await stop.finish("用法：stop（不接受参数）。")
    if not await SUPERUSER(bot, event):
        await stop.finish("停止会话 AI 处理需要超级用户权限。")
    harness = get_harness()
    try:
        stopped = await harness.stop(await _reference(state))
    except HarnessError as exc:
        await stop.finish(str(exc))
    if stopped:
        await stop.finish("已停止当前会话的 AI 处理。")
    await stop.finish("当前没有待停止的 AI 处理。")
