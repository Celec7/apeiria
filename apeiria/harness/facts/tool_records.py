"""Persist tool review, intent and execution facts through explicit callbacks."""

import json
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from apeiria.db.models import AIEventRow
from apeiria.harness.facts.materials import put
from apeiria.harness.types import (
    Execution,
    Fact,
    HarnessError,
    Invocation,
    ReviewReport,
    StepStarted,
    ToolFinished,
    ToolInfo,
    ToolRecordError,
    ToolReviewed,
    ToolStarted,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from apeiria.db import DbWriteGate

MAX_INLINE_TOOL_RESULT_BYTES = 8 * 1024
AppendFact = Callable[["AsyncSession", str, str, Fact], Awaitable[None]]


class ToolRecords:
    """Implement execution callbacks without exposing sessions to tool providers."""

    def __init__(
        self,
        gate: DbWriteGate,
        append: AppendFact,
        step: StepStarted,
    ) -> None:
        """Bind the write gate, fact appender and program-selected step."""
        self._gate = gate
        self._append = append
        self._step = step

    async def reviewed(self, invocation: Invocation, report: ReviewReport) -> str:
        """Commit exact review material and its ordered result before proceeding."""
        try:
            async with self._gate.write() as session:
                key = f"tool:{self._step.step_id}:{invocation.call_id}:review"
                existing = await session.scalar(
                    select(AIEventRow.id).where(
                        AIEventRow.run_id == self._step.run_id,
                        AIEventRow.key == key,
                    )
                )
                if existing is not None:
                    reason = "工具审查已经存在，不能因此重复处理调用"
                    raise HarnessError(reason)  # noqa: TRY301 - translate at owner boundary.
                reference = await put(
                    session,
                    self._step.run_id,
                    "tool.review",
                    report.model_dump(mode="json"),
                )
                await self._append(
                    session,
                    self._step.run_id,
                    key,
                    ToolReviewed(
                        run_id=self._step.run_id,
                        step_id=self._step.step_id,
                        call_id=invocation.call_id,
                        tool=ToolInfo.model_validate(
                            invocation.model_dump(
                                exclude={"call_id", "arguments", "required_role"}
                            )
                        ),
                        decision=report.decision,
                        material_ref=reference,
                    ),
                )
                return reference
        except (SQLAlchemyError, HarnessError) as exc:
            raise ToolRecordError(invocation.call_id) from exc

    async def started(self, invocation: Invocation) -> None:
        """Require a committed normalized intent before a handler can begin."""
        try:
            async with self._gate.write() as session:
                key = f"tool:{self._step.step_id}:{invocation.call_id}:start"
                existing = await session.scalar(
                    select(AIEventRow.id).where(
                        AIEventRow.run_id == self._step.run_id, AIEventRow.key == key
                    )
                )
                if existing is not None:
                    reason = "工具意图已经存在，不能因此再次执行副作用"
                    raise HarnessError(reason)  # noqa: TRY301 - translate at owner boundary.
                reference = await put(
                    session,
                    self._step.run_id,
                    "tool.invocation",
                    invocation.model_dump(mode="json"),
                )
                await self._append(
                    session,
                    self._step.run_id,
                    key,
                    ToolStarted(
                        run_id=self._step.run_id,
                        step_id=self._step.step_id,
                        call_id=invocation.call_id,
                        tool=ToolInfo.model_validate(
                            invocation.model_dump(
                                exclude={"call_id", "arguments", "required_role"}
                            )
                        ),
                        invocation_ref=reference,
                    ),
                )
        except (SQLAlchemyError, HarnessError) as exc:
            raise ToolRecordError(invocation.call_id) from exc

    async def finished(self, execution: Execution) -> Execution:
        """Persist a bounded presentation and retain oversized content by reference."""
        invocation = execution.invocation
        try:
            async with self._gate.write() as session:
                retained = execution
                if (
                    len(execution.content.encode("utf-8"))
                    > MAX_INLINE_TOOL_RESULT_BYTES
                ):
                    result_ref = await put(
                        session,
                        self._step.run_id,
                        "tool.result",
                        {"content": execution.content},
                    )
                    preview = _tool_result_preview(execution, result_ref)
                    output = execution.output.model_copy(
                        update={
                            "data": None,
                            "limits": (*execution.output.limits, "large_result_saved"),
                        }
                    )
                    retained = execution.model_copy(
                        update={
                            "output": output,
                            "content": preview,
                            "result_ref": result_ref,
                        }
                    )
                reference = await put(
                    session,
                    self._step.run_id,
                    "tool.execution.v2",
                    retained.model_dump(mode="json"),
                )
                await self._append(
                    session,
                    self._step.run_id,
                    f"tool:{self._step.step_id}:{invocation.call_id}:end",
                    ToolFinished(
                        run_id=self._step.run_id,
                        step_id=self._step.step_id,
                        call_id=invocation.call_id,
                        tool=ToolInfo.model_validate(
                            invocation.model_dump(
                                exclude={"call_id", "arguments", "required_role"}
                            )
                        ),
                        started=execution.started,
                        status=retained.output.status,
                        execution_ref=reference,
                    ),
                )
        except (SQLAlchemyError, HarnessError) as exc:
            raise ToolRecordError(invocation.call_id, execution.output) from exc
        return retained


def _tool_result_preview(execution: Execution, reference: str) -> str:
    """Keep effect controls and a short untrusted excerpt beside its scoped ID."""
    content = execution.content
    preview = content[:2048]
    omitted = len(content.encode("utf-8")) - len(preview.encode("utf-8"))
    return json.dumps(
        {
            "status": execution.output.status,
            "effects": execution.output.effects,
            "feedback": [
                item.model_dump(mode="json") for item in execution.output.feedback
            ],
            "error": (
                execution.output.error.model_dump(mode="json")
                if execution.output.error
                else None
            ),
            "result_ref": reference,
            "preview": preview,
            "omitted_bytes": omitted,
            "source": {
                "kind": "tool_result",
                "owner": execution.invocation.owner,
                "name": execution.invocation.name,
                "content_trust": "untrusted_reference",
            },
        },
        ensure_ascii=False,
        allow_nan=False,
    )
