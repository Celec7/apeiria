"""Assemble and extend one Runner's model-visible conversation context."""

import json
from typing import TYPE_CHECKING

from apeiria.harness.context import context_views
from apeiria.harness.context.contexts import MAX_RESPONSES
from apeiria.harness.execution.runner_messages import (
    CONTEXT_GAP,
    STEER_NOTICE,
    SYSTEM,
    _steered_context,
    _task_cancellation_notice,
    _task_messages,
)
from apeiria.harness.facts.validation import trigger_sources
from apeiria.harness.types import PreparedContext, Run, ScheduledTask
from apeiria.memory import MemoryCoverage
from apeiria.messaging import Channel, MessageRef
from apeiria.messaging.adapters.platforms import spec_for
from apeiria.models import SystemMessage, Text, TranscriptMessage, UserMessage
from apeiria.platforms.values import PlatformKey

if TYPE_CHECKING:
    from apeiria.harness.execution.runner import Runner


def _markdown_capability(channel: Channel | None) -> tuple[str, str | None]:
    """Read Markdown state and dialect from the platform declaration."""
    if channel is None:
        return "unsupported", None
    spec = spec_for(PlatformKey.parse(channel.platform)).content_spec("markdown")
    if (
        spec is None
        or not spec.supports(channel.kind, "target")
        or spec.dialect is None
    ):
        return "unsupported", None
    return "supported", spec.dialect


async def input_message(runner: Runner, reference: MessageRef) -> UserMessage:
    """Serialize a verified source without losing its sender or identity."""
    return await runner._runs.project(reference)


async def inputs(
    runner: Runner,
    run: Run,
    persona: str,
    context: PreparedContext | None,
) -> tuple[list[TranscriptMessage], int]:
    """Keep fixed rules first, then append persona and validated conversation."""
    tasks = (
        await runner._agent_tasks.active_for_run(run.id)
        if runner._agent_tasks is not None and run.tasks
        else run.tasks
    )
    channel = await runner._messages.get_channel(run.channel_id)
    markdown_state, markdown_syntax = _markdown_capability(channel)
    platform_frame = Text(
        text=json.dumps(
            {
                "source": "harness_platform_capabilities",
                "platform": channel.platform if channel else None,
                "markdown": {
                    "state": markdown_state,
                    "syntax": markdown_syntax,
                    "instruction": (
                        "Use the declared native syntax unchanged. "
                        "Choose text when Markdown is unavailable."
                    ),
                },
            },
            ensure_ascii=False,
        )
    )
    result: list[TranscriptMessage] = [
        SystemMessage(content=(Text(text=SYSTEM), platform_frame)),
        SystemMessage(content=(Text(text=persona),)),
    ]
    if context is not None:
        for turn in context.turns:
            result.extend(turn.messages)
        result.extend(context.warm_history)
        turn_start = len(result)
        memory = context_views.memory_message(context)
        if context.snapshot.mode == "heuristic":
            result.extend(context.fresh_messages)
            if memory is not None:
                result.append(memory)
            if context.omitted:
                result.append(SystemMessage(content=(Text(text=CONTEXT_GAP),)))
        else:
            if memory is not None:
                result.append(memory)
            if context.omitted:
                result.append(SystemMessage(content=(Text(text=CONTEXT_GAP),)))
            result.extend(context.fresh_messages)
    else:
        result.extend(
            [await input_message(runner, ref) for ref in trigger_sources(run)]
        )
        turn_start = len(result)
    result.extend(_task_messages(tasks))
    return result, turn_start


async def steer(  # noqa: C901 - combine due task and persisted message triggers.
    runner: Runner,
    run: Run,
    context: PreparedContext | None,
    messages: list[TranscriptMessage],
) -> tuple[Run, PreparedContext | None]:
    """Append newly claimed messages after a complete tool batch."""
    tasks: tuple[ScheduledTask, ...] = ()
    if runner._agent_tasks is not None:
        tasks = await runner._agent_tasks.reserve_due(run.channel_id)
        if tasks and not await runner._agent_tasks.bind(run.id, tasks):
            await runner._agent_tasks.release(tasks)
            tasks = ()
    try:
        updated = await runner._runs.steer(run.id, tasks=tasks)
    except Exception:
        if tasks and runner._agent_tasks is not None:
            current = await runner._runs.get(run.id)
            attached = {task.id for task in current.tasks} if current else set()
            await runner._agent_tasks.unbind(
                run.id, tuple(task for task in tasks if task.id not in attached)
            )
        raise
    added = updated.inputs[len(run.inputs) :]
    added_tasks = updated.tasks[len(run.tasks) :]
    cancelled_tasks = (
        await runner._agent_tasks.cancelled_for_run(run.id)
        if runner._agent_tasks is not None
        else ()
    )
    if not added and not added_tasks:
        if cancelled_tasks:
            messages.append(_task_cancellation_notice(cancelled_tasks))
        return updated, context
    seen = added
    if context is not None:
        responses = await runner._messages.responses(
            added,
            after=max(context.cursor_id, min(reference.id for reference in added)),
            limit=MAX_RESPONSES + 1,
        )
        valid = tuple(
            message.ref for message in responses[:MAX_RESPONSES] if not message.recalled
        )
        seen = tuple(sorted((*added, *valid), key=lambda reference: reference.seq))
        if len(responses) > MAX_RESPONSES or any(
            message.recalled for message in responses
        ):
            messages.append(SystemMessage(content=(Text(text=CONTEXT_GAP),)))
        context = _steered_context(context, added, seen)
        if added_tasks:
            sources = {
                reference.id: reference
                for reference in (
                    *context.sources,
                    *(task.source for task in added_tasks),
                )
            }
            turn_sources = {
                reference.id: reference
                for reference in (
                    *context.turn_sources,
                    *(task.source for task in added_tasks),
                )
            }
            context = context.model_copy(
                update={
                    "sources": tuple(sources[key] for key in sorted(sources)),
                    "turn_sources": tuple(
                        turn_sources[key] for key in sorted(turn_sources)
                    ),
                }
            )
    messages.append(SystemMessage(content=(Text(text=STEER_NOTICE),)))
    messages.extend([await input_message(runner, reference) for reference in seen])
    messages.extend(_task_messages(added_tasks))
    if cancelled_tasks:
        messages.append(_task_cancellation_notice(cancelled_tasks))
    return updated, context


FORGET_FENCE_NOTICE = (
    "记忆遗忘已提交。已删除的内容及其派生上下文不得再被引用、重建或"
    "用作当前事实。请基于剩余合法材料继续，或结束本轮。"
)


async def fence_after_memory_forget(
    runner: Runner,
    run: Run,
    context: PreparedContext | None,
    messages: list[TranscriptMessage],
    *,
    uncertain: bool,
) -> tuple[list[TranscriptMessage], PreparedContext | None]:
    """Drop derived context before another model call can reuse forgotten content."""
    if context is not None:
        context = context.model_copy(
            update={
                "turns": (),
                "turn_refs": (),
                "memory_items": (),
                "memory_status": "no_hit",
                "memory_degraded": (),
                "memory_coverage": MemoryCoverage(),
                "memory_dropped": 0,
                "memory_marker": "",
                "sources": () if uncertain else context.fresh_sources,
                "turn_sources": () if uncertain else context.turn_sources,
                "cursor_id": (
                    context.snapshot.cursor_id if uncertain else context.cursor_id
                ),
                "cursor_seq": (
                    context.snapshot.cursor_seq if uncertain else context.cursor_seq
                ),
                "represented": (
                    context.snapshot.represented if uncertain else context.represented
                ),
                "outbound_ids": (
                    context.snapshot.outbound_ids if uncertain else context.outbound_ids
                ),
            }
        )
        messages = (
            messages[:2] if uncertain else [*messages[:2], *context.fresh_messages]
        )
    else:
        messages = [
            *messages[:2],
            *[await input_message(runner, ref) for ref in trigger_sources(run)],
        ]
    await runner._execution.tasks.cancel_run(run.id)
    if not uncertain:
        messages.append(SystemMessage(content=(Text(text=FORGET_FENCE_NOTICE),)))
    return messages, context
