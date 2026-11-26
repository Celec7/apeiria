"""Persist and read background tool task facts for their owning Records."""

import json
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Literal

from sqlalchemy import select

from apeiria.db.models import AIEventRow, AIRunRow
from apeiria.harness.facts.eventlog import decode
from apeiria.harness.facts.materials import Materials, expire_tool_task, hold, put
from apeiria.harness.types import (
    BackgroundTaskResult,
    Fact,
    HarnessError,
    Invocation,
    StepStarted,
    ToolInfo,
    ToolOutput,
    ToolResultSlice,
    ToolStarted,
    ToolTaskCompleted,
    ToolTaskStarted,
)

MAX_TOOL_RESULT_SLICE = 4 * 1024

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from apeiria.db import DbWriteGate
    from apeiria.messaging import (
        MessageRef,
    )


class ToolTaskFacts:
    """Persist and read background tool task facts for their owning run."""

    def __init__(
        self,
        gate: DbWriteGate,
        append: Callable[[AsyncSession, str, str, Fact], Awaitable[None]],
        materials: Materials,
    ) -> None:
        """Bind the write gate, publication callback and material owner."""
        self._gate = gate
        self._append = append
        self.materials = materials

    async def start_tool_task(
        self,
        task_id: str,
        run_id: str,
        step_id: str,
        invocation: Invocation,
        *,
        generation: int,
        sources: tuple[MessageRef, ...],
        review_ref: str | None = None,
    ) -> ToolTaskStarted:
        """Persist one background declaration before its handler is scheduled."""
        if not invocation.background or (
            invocation.effects == "action" and review_ref is None
        ):
            reason = "后台任务缺少声明或行动 Review"
            raise HarnessError(reason)
        async with self._gate.write() as session:
            row = await session.scalar(
                select(AIEventRow)
                .where(
                    AIEventRow.run_id == run_id,
                    AIEventRow.payload["kind"].as_string() == "tool.started",
                    AIEventRow.payload["step_id"].as_string() == step_id,
                    AIEventRow.payload["call_id"].as_string() == invocation.call_id,
                )
                .order_by(AIEventRow.id.desc())
                .limit(1)
            )
            started = decode(row).fact if row is not None else None
            if not isinstance(started, ToolStarted):
                raise HarnessError("后台工具缺少已提交的执行意图")
            await hold(session, started.invocation_ref, "tool_task", task_id)
            fact = ToolTaskStarted(
                run_id=run_id,
                step_id=step_id,
                call_id=invocation.call_id,
                task_id=task_id,
                tool=ToolInfo.model_validate(
                    invocation.model_dump(
                        exclude={"call_id", "arguments", "required_role"}
                    )
                ),
                invocation_ref=started.invocation_ref,
                review_ref=review_ref,
                generation=generation,
                sources=sources,
            )
            await self._append(session, run_id, f"tool-task:{task_id}:start", fact)
            return fact

    async def complete_tool_task(
        self,
        started: ToolTaskStarted,
        status: Literal["success", "failed", "unknown", "cancelled", "interrupted"],
        *,
        output: ToolOutput | None = None,
        code: str | None = None,
    ) -> ToolTaskCompleted:
        """Persist the detached result and its finite task-owned material hold."""
        if (status in {"success", "failed", "unknown"}) != (output is not None):
            raise HarnessError("后台任务结果与执行状态不匹配")
        async with self._gate.write() as session:
            reference = (
                await put(
                    session,
                    started.task_id,
                    "tool.task.result.v2",
                    {"output": output.model_dump(mode="json")},
                    owner_kind="tool_task",
                )
                if output is not None
                else None
            )
            fact = ToolTaskCompleted(
                run_id=started.run_id,
                step_id=started.step_id,
                call_id=started.call_id,
                task_id=started.task_id,
                status=status,
                result_ref=reference,
                code=code,
            )
            await self._append(
                session, started.run_id, f"tool-task:{started.task_id}:finish", fact
            )
            await expire_tool_task(
                session,
                started.task_id,
                time.time_ns() // 1_000_000,
            )
            return fact

    async def background_tasks(self, run_id: str) -> tuple[BackgroundTaskResult, ...]:
        """Read task lifecycle facts and authorized result values for one Run."""
        async with self._gate.read() as session:
            run = await session.get(AIRunRow, run_id)
            if run is None:
                raise HarnessError("后台任务所属执行不存在")
            rows = await session.scalars(
                select(AIEventRow)
                .where(
                    AIEventRow.channel_id == run.channel_id,
                    AIEventRow.payload["kind"]
                    .as_string()
                    .in_(
                        {
                            "tool.task.started",
                            "tool.task.completed",
                            "step.started",
                        }
                    ),
                )
                .order_by(AIEventRow.seq)
            )
            events = tuple(decode(row).fact for row in rows)
        started: dict[str, ToolTaskStarted] = {}
        finished: dict[str, ToolTaskCompleted] = {}
        consumed: dict[str, str] = {}
        selected: set[str] = set()
        for fact in events:
            if isinstance(fact, ToolTaskStarted):
                started[fact.task_id] = fact
                if fact.run_id == run_id:
                    selected.add(fact.task_id)
            elif isinstance(fact, ToolTaskCompleted):
                finished[fact.task_id] = fact
            elif isinstance(fact, StepStarted):
                consumed.update(dict.fromkeys(fact.tool_tasks, fact.step_id))
        result = []
        for task_id in selected:
            fact = started.get(task_id)
            if fact is None:
                raise HarnessError("Run 引用的后台任务事实不存在")  # noqa: TRY003
            completion = finished.get(task_id)
            material = (
                await self.materials.get_tool_task(task_id, completion.result_ref)
                if completion is not None and completion.result_ref is not None
                else None
            )
            payload = material.value.get("output") if material is not None else None
            result.append(
                BackgroundTaskResult(
                    task_id=task_id,
                    call_id=fact.call_id,
                    tool=fact.tool,
                    origin_run_id=fact.run_id,
                    generation=fact.generation,
                    sources=fact.sources,
                    status=completion.status if completion else "running",
                    result_ref=completion.result_ref if completion else None,
                    output=payload,
                    consumed_by_step=consumed.get(task_id),
                )
            )
        return tuple(result)

    async def ready_background_tasks(
        self, run_id: str
    ) -> tuple[BackgroundTaskResult, ...]:
        """Return completed results not yet included in a persisted model step."""
        return tuple(
            task
            for task in await self.background_tasks(run_id)
            if task.status in {"success", "failed", "unknown"}
            and task.consumed_by_step is None
        )

    async def read_background_task(
        self, run_id: str, task_id: str, start: int, length: int
    ) -> ToolResultSlice:
        """Read a bounded result range only through the owning Run's task relation."""
        if start < 0 or not 1 <= length <= MAX_TOOL_RESULT_SLICE:
            raise HarnessError("后台任务结果读取范围无效")
        task = next(
            (
                item
                for item in await self.background_tasks(run_id)
                if item.task_id == task_id
            ),
            None,
        )
        if task is None or task.result_ref is None:
            raise HarnessError("后台任务或其结果不属于当前执行")
        material = await self.materials.get_tool_task(task_id, task.result_ref)
        if material is None:
            raise HarnessError("后台任务结果已过期")
        content = json.dumps(
            material.value["output"], ensure_ascii=False, allow_nan=False
        )
        end = min(len(content), start + length)
        return ToolResultSlice(
            text=content[start:end],
            start=start,
            next=end if end < len(content) else None,
            total=len(content),
        )

    async def unsettled_background_tasks(self) -> tuple[ToolTaskStarted, ...]:
        """Find declared tasks with no completion fact for process restart recovery."""
        async with self._gate.read() as session:
            rows = await session.scalars(
                select(AIEventRow)
                .where(
                    AIEventRow.payload["kind"]
                    .as_string()
                    .in_({"tool.task.started", "tool.task.completed"})
                )
                .order_by(AIEventRow.id)
            )
            facts = tuple(decode(row).fact for row in rows)
        started = {
            fact.task_id: fact for fact in facts if isinstance(fact, ToolTaskStarted)
        }
        completed = {
            fact.task_id for fact in facts if isinstance(fact, ToolTaskCompleted)
        }
        return tuple(
            fact for task_id, fact in started.items() if task_id not in completed
        )
