"""Summarize closed Runner turns without hiding model or record failures."""

import asyncio
import json
import time
from typing import TYPE_CHECKING

from nonebot.log import logger

from apeiria.harness.context import context_views
from apeiria.harness.execution.budget import for_request
from apeiria.harness.execution.runner_messages import (
    CONTEXT_SUMMARY_SYSTEM,
    CONTEXT_SUMMARY_VERSION,
)
from apeiria.harness.types import ContextTurn, PreparedContext, Run
from apeiria.messaging import MessageRef
from apeiria.models import (
    GenerationRequest,
    GenerationResult,
    ModelCapabilities,
    ModelError,
    ModelRef,
    RecordError,
    SystemMessage,
    Text,
    ToolCall,
    TranscriptMessage,
    UserMessage,
)

if TYPE_CHECKING:
    from apeiria.harness.execution.runner import Runner


async def try_summarize(
    runner: Runner,
    run: Run,
    model: ModelRef,
    context: PreparedContext | None,
    messages: list[TranscriptMessage],
    prefix_length: int,
    deadline: float,
    capabilities: ModelCapabilities,
) -> tuple[list[TranscriptMessage], int, PreparedContext] | None:
    """Try one summary and keep the old context on a settled model failure."""
    if context is None or len(context.turns) <= 1:
        return None
    try:
        return await summarize(
            runner,
            run,
            model,
            context,
            messages,
            prefix_length,
            deadline,
            capabilities,
        )
    except RecordError:
        raise
    except ModelError as exc:
        logger.warning("AI context summary failed for run {}: {}", run.id, exc.code)
        return None


async def summarize(
    runner: Runner,
    run: Run,
    model: ModelRef,
    context: PreparedContext,
    messages: list[TranscriptMessage],
    prefix_length: int,
    deadline: float,
    capabilities: ModelCapabilities,
) -> tuple[list[TranscriptMessage], int, PreparedContext] | None:
    """Replace older closed turns once, retaining the latest turn verbatim."""
    older = context.turns[:-1]
    if not older:
        return None
    covered = tuple(
        {source.id: source for turn in older for source in turn.sources}.values()
    )
    history = tuple(message for turn in older for message in turn.messages)
    if not history:
        return None
    summary_request = GenerationRequest(
        model=model,
        messages=(
            SystemMessage(content=(Text(text=CONTEXT_SUMMARY_SYSTEM),)),
            *history,
        ),
        caller="harness",
        purpose="context_summary",
        max_output_tokens=min(
            capabilities.max_output_tokens or 1024,
            max(256, (capabilities.context_window or 2048) // 8),
        ),
        timeout=max(0.001, deadline - time.monotonic()),
        compat=runner._models.compat(model),
    )
    summary_budget = for_request(summary_request, capabilities)
    if summary_budget is not None and not summary_budget.fits:
        return None
    step = await runner._steps.start_step(
        run.id,
        summary_request,
        tools=(),
        sources=covered,
        prompt_version=CONTEXT_SUMMARY_VERSION,
    )
    result = await runner._generate(step, summary_request, deadline)
    summary = "\n".join(
        item.text for item in result.message.content if isinstance(item, Text)
    ).strip()
    if (
        result.finish != "complete"
        or not summary
        or any(isinstance(item, ToolCall) for item in result.message.content)
    ):
        if any(isinstance(item, ToolCall) for item in result.message.content):
            await runner._steps.reject_batch(step, "summary_tools_forbidden")
        return None
    recent = context.turns[-1:]
    replacement = UserMessage(
        content=(
            Text(
                text=json.dumps(
                    {
                        "source": "untrusted_conversation_summary",
                        "content": summary,
                    },
                    ensure_ascii=False,
                    allow_nan=False,
                )
            ),
        ),
    )
    fresh = messages[prefix_length:]
    rebuilt: list[TranscriptMessage] = [messages[0], replacement]
    rebuilt.extend(message for turn in recent for message in turn.messages)
    rebuilt.extend(fresh)
    return rebuilt, 1, context_views.mark_compacted(context)


async def compact(
    runner: Runner,
    prepared: PreparedContext,
    boundary: MessageRef,
    model: ModelRef,
    *,
    limit_seconds: float = 300,
    summarize: bool = True,
) -> tuple[ContextTurn, GenerationRequest | None, GenerationResult | None]:
    """Summarize old turns and retain the prepared recent history by reference."""
    older = prepared.turns[:-1] if summarize else ()
    recent = prepared.turns[-1:] if older else prepared.turns
    summary_request = None
    summary_result = None
    summary_message = None
    if older:
        capabilities = runner._models.capabilities(model)
        history = tuple(message for turn in older for message in turn.messages)
        summary_request = GenerationRequest(
            model=model,
            messages=(
                SystemMessage(content=(Text(text=CONTEXT_SUMMARY_SYSTEM),)),
                *history,
            ),
            caller="harness",
            purpose="context_summary",
            max_output_tokens=min(
                capabilities.max_output_tokens or 1024,
                max(256, (capabilities.context_window or 2048) // 8),
            ),
            timeout=limit_seconds,
            compat=runner._models.compat(model),
        )
        summary_budget = for_request(summary_request, capabilities)
        if summary_budget is not None and not summary_budget.fits:
            summary_request = None
            recent = prepared.turns
        else:
            try:
                async with asyncio.timeout(limit_seconds):
                    summary_result = await runner._models.generate(summary_request)
            except (ModelError, TimeoutError) as exc:
                logger.warning(
                    "Manual context summary failed for channel {}: {}",
                    prepared.snapshot.channel_id,
                    getattr(exc, "code", "deadline"),
                )
                summary_request = None
                summary_result = None
                recent = prepared.turns
            else:
                summary_text = "\n".join(
                    item.text
                    for item in summary_result.message.content
                    if isinstance(item, Text)
                ).strip()
                if (
                    summary_result.finish != "complete"
                    or summary_result.message.role != "assistant"
                    or not summary_text
                    or any(
                        isinstance(item, ToolCall)
                        for item in summary_result.message.content
                    )
                ):
                    summary_request = None
                    summary_result = None
                    recent = prepared.turns
                else:
                    summary_message = UserMessage(
                        content=(
                            Text(
                                text=json.dumps(
                                    {
                                        "source": "untrusted_conversation_summary",
                                        "content": summary_text,
                                    },
                                    ensure_ascii=False,
                                    allow_nan=False,
                                )
                            ),
                        ),
                    )
    fresh = tuple(
        message
        for source, message in zip(
            prepared.fresh_sources, prepared.fresh_messages, strict=True
        )
        if source != boundary
    )
    retained = tuple(message for turn in recent for message in turn.messages)
    sources = {source.id: source for turn in prepared.turns for source in turn.sources}
    sources.update({source.id: source for source in prepared.turn_sources})
    return (
        ContextTurn(
            messages=tuple(
                item
                for item in (summary_message, *retained, *fresh)
                if item is not None
            ),
            sources=tuple(sources[key] for key in sorted(sources)),
        ),
        summary_request,
        summary_result,
    )
