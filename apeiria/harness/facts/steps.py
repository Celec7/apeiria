"""Persist model steps and watchdog facts inside their Records transaction."""

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from sqlalchemy import select

from apeiria.db.models import AIEventRow, AIRunRow
from apeiria.harness.facts.materials import put
from apeiria.harness.facts.tool_records import ToolRecords
from apeiria.harness.types import (
    BatchRejected,
    CallInfo,
    Fact,
    HarnessError,
    StepFailed,
    StepFinished,
    StepStarted,
    ToolInfo,
    WatchdogObserved,
    WatchdogRequested,
)
from apeiria.models import (
    GenerationRequest,
    GenerationResult,
    ModelRef,
    ToolCall,
)

MAX_WATCHDOG_OUTPUT_TOKENS = 512
MAX_WATCHDOG_TIMEOUT = 10


if TYPE_CHECKING:
    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from apeiria.db import DbWriteGate
    from apeiria.messaging import (
        InteractionRef,
        MessageRef,
    )


async def _open_step(  # noqa: C901 - one bounded pass over this run.
    session: AsyncSession, run_id: str
) -> bool:
    """Report whether the Run still has an unclosed model step or tool batch."""
    rows = await session.scalars(
        select(AIEventRow).where(AIEventRow.run_id == run_id).order_by(AIEventRow.id)
    )
    open_step: str | None = None
    pending_calls = 0
    for row in rows:
        payload = row.payload
        kind = payload.get("kind")
        step_id = payload.get("step_id")
        if kind == "step.started":
            if open_step is not None or pending_calls:
                return True
            open_step = step_id
        elif kind == "step.finished":
            if open_step != step_id:
                return True
            pending_calls = len(payload.get("calls", ()))
            if not pending_calls:
                open_step = None
        elif kind in {"step.failed", "batch.rejected"}:
            if open_step != step_id:
                return True
            open_step = None
            pending_calls = 0
        elif kind == "tool.finished":
            if open_step is None or pending_calls <= 0:
                return True
            pending_calls -= 1
            if pending_calls == 0:
                open_step = None
    return open_step is not None or pending_calls > 0


class StepFacts:
    """Persist model steps and watchdog facts inside their owning transaction."""

    def __init__(
        self,
        gate: DbWriteGate,
        append: Callable[[AsyncSession, str, str, Fact], Awaitable[None]],
    ) -> None:
        """Bind the write gate and the Records publication callback."""
        self._gate = gate
        self._append = append

    async def start_step(
        self,
        run_id: str,
        request: GenerationRequest,
        *,
        tools: tuple[ToolInfo, ...],
        sources: tuple[MessageRef, ...],
        interaction_sources: tuple[InteractionRef, ...] = (),
        tool_tasks: tuple[str, ...] = (),
        prompt_version: str | None = None,
    ) -> StepStarted:
        """Store exact input and declaration identity before a model request starts."""
        if tuple(item.wire_name for item in tools) != tuple(
            item.name for item in request.tools
        ):
            reason = "模型工具参数与注册快照不一致"
            raise HarnessError(reason)
        normalized = request
        async with self._gate.write() as session:
            if await _open_step(session, run_id):
                reason = "上一模型步骤或工具批次尚未闭合"
                raise HarnessError(reason)
            value: dict[str, JsonValue] = {
                "version": 1,
                "model": normalized.model.model_dump(mode="json"),
                "caller": normalized.caller,
                "purpose": normalized.purpose,
                "options": {
                    "max_output_tokens": normalized.max_output_tokens,
                    "temperature": normalized.temperature,
                    "timeout": normalized.timeout,
                    "json_output": normalized.json_output,
                    "json_schema": normalized.json_schema,
                    "reasoning_level": normalized.reasoning_level,
                    "cache_retention": normalized.cache_retention,
                    "session_id": normalized.session_id,
                    "provider_options": normalized.provider_options,
                },
                "messages": [
                    await put(
                        session,
                        run_id,
                        "model.transcript.message",
                        item.model_dump(mode="json"),
                    )
                    for item in normalized.messages
                ],
                "tools": [
                    await put(
                        session, run_id, "model.tool", item.model_dump(mode="json")
                    )
                    for item in normalized.tools
                ],
                "compat": normalized.compat.model_dump(mode="json"),
            }
            reference = await put(session, run_id, "model.transcript", value)
            fact = StepStarted(
                run_id=run_id,
                step_id=uuid4().hex,
                request_ref=reference,
                prompt_version=prompt_version,
                tools=tools,
                sources=sources,
                interaction_sources=interaction_sources,
                tool_tasks=tool_tasks,
            )
            await self._append(session, run_id, f"step:{fact.step_id}:start", fact)
            return fact

    async def request_watchdog(
        self,
        step: StepStarted,
        model: ModelRef,
        request: GenerationRequest,
        *,
        assessment_id: str,
        prompt_version: str,
    ) -> WatchdogRequested:
        """Persist one bounded no-tool request before asking the model provider."""
        if (
            request.caller != "harness"
            or request.purpose != "harness_watchdog"
            or request.tools
            or request.model != model
            or request.max_output_tokens is None
            or request.max_output_tokens > MAX_WATCHDOG_OUTPUT_TOKENS
            or request.timeout > MAX_WATCHDOG_TIMEOUT
        ):
            raise HarnessError("运行期监督请求必须独立、无工具且有界")
        async with self._gate.write() as session:
            reference = await put(
                session,
                step.run_id,
                "watchdog.request",
                request.model_dump(mode="json"),
            )
            run = await session.get(AIRunRow, step.run_id)
            if run is None:
                raise HarnessError("监督所属 Run 不存在")  # noqa: TRY003
            fact = WatchdogRequested(
                run_id=step.run_id,
                assessment_id=assessment_id,
                step_id=step.step_id,
                generation=run.context["generation"],
                model=model,
                request_ref=reference,
                prompt_version=prompt_version,
            )
            await self._append(
                session,
                step.run_id,
                f"watchdog:{assessment_id}:request",
                fact,
            )
            return fact

    async def observe_watchdog(
        self,
        request: WatchdogRequested,
        *,
        status: Literal["complete", "failed"],
        disposition: Literal["continue", "correct", "stop", "none"],
        result: GenerationResult | None,
        code: str,
    ) -> WatchdogObserved:
        """Persist the actual supervision response or its bounded failure code."""
        if status == "complete" and result is None:
            raise HarnessError("运行期监督状态缺少对应模型证据")
        async with self._gate.write() as session:
            reference = (
                await put(
                    session,
                    request.run_id,
                    "watchdog.report",
                    result.model_dump(mode="json"),
                )
                if result is not None
                else None
            )
            fact = WatchdogObserved(
                run_id=request.run_id,
                assessment_id=request.assessment_id,
                generation=request.generation,
                status=status,
                disposition=disposition,
                report_ref=reference,
                code=code,
            )
            await self._append(
                session,
                request.run_id,
                f"watchdog:{request.assessment_id}:observed",
                fact,
            )
            return fact

    async def finish_step(self, step: StepStarted, result: GenerationResult) -> None:
        """Record already settled generation before interpreting any tool calls."""
        async with self._gate.write() as session:
            reference = await put(
                session, step.run_id, "model.result", result.model_dump(mode="json")
            )
            fact = StepFinished(
                run_id=step.run_id,
                step_id=step.step_id,
                call_id=result.call_id,
                result_ref=reference,
                finish=result.finish,
                calls=tuple(
                    CallInfo(id=item.id, name=item.name)
                    for item in result.message.content
                    if isinstance(item, ToolCall)
                ),
            )
            await self._append(session, step.run_id, f"step:{step.step_id}:end", fact)

    async def fail_step(
        self,
        step: StepStarted,
        code: str,
        *,
        call_id: str | None = None,
        result: GenerationResult | None = None,
    ) -> None:
        """Preserve available unsettled output without permitting tool execution."""
        async with self._gate.write() as session:
            reference = (
                await put(
                    session, step.run_id, "model.result", result.model_dump(mode="json")
                )
                if result is not None
                else None
            )
            fact = StepFailed(
                run_id=step.run_id,
                step_id=step.step_id,
                code=code,
                call_id=call_id,
                result_ref=reference,
            )
            await self._append(session, step.run_id, f"step:{step.step_id}:end", fact)

    async def reject_batch(self, step: StepStarted, code: str) -> None:
        """Close an invalid response's entire tool batch without claiming effects."""
        async with self._gate.write() as session:
            await self._append(
                session,
                step.run_id,
                f"step:{step.step_id}:reject",
                BatchRejected(run_id=step.run_id, step_id=step.step_id, code=code),
            )

    def tools(self, step: StepStarted) -> ToolRecords:
        """Bind durable tool callbacks to one program-selected model step."""
        return ToolRecords(self._gate, self._append, step)
