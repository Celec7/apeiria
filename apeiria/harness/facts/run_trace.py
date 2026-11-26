"""Project retained harness facts into bounded run timelines."""

import re

from apeiria.harness.facts.eventlog import Events
from apeiria.harness.types import AIEvent, HarnessError, ToolInfo, Value

MAX_RUN_FACT_PAGE = 200
MAX_RUN_FACT_SCAN_PAGES = 32

RUN_TRACE_KINDS = frozenset(
    {
        "run.started",
        "run.ended",
        "step.started",
        "step.finished",
        "step.failed",
        "batch.rejected",
        "tool.reviewed",
        "tool.started",
        "tool.finished",
        "tool.task.started",
        "tool.task.completed",
        "outbound.requested",
        "delivery.observed",
        "watchdog.requested",
        "watchdog.observed",
    }
)


def trace_event(event: AIEvent) -> RunTraceEvent | None:
    """Project one retained fact without exposing its raw event payload."""
    fact = event.fact
    if fact.kind not in RUN_TRACE_KINDS:
        return None
    status = getattr(fact, "status", None) or getattr(fact, "decision", None)
    return RunTraceEvent(
        event_id=event.id,
        at_ms=event.created_at_ms,
        kind=fact.kind,
        step_id=getattr(fact, "step_id", None),
        call_id=getattr(fact, "call_id", None),
        task_id=getattr(fact, "task_id", None),
        tool=getattr(fact, "tool", None),
        status=status,
        outcome=getattr(fact, "outcome", None) or getattr(fact, "disposition", None),
        finish=getattr(fact, "finish", None),
        code=getattr(fact, "code", None),
    )


class RunTraceEvent(Value):
    """Expose only the stable identifiers and outcomes needed by a run timeline."""

    event_id: int
    at_ms: int
    kind: str
    step_id: str | None = None
    call_id: str | None = None
    task_id: str | None = None
    tool: ToolInfo | None = None
    status: str | None = None
    outcome: str | None = None
    finish: str | None = None
    code: str | None = None


class RunTracePage(Value):
    """Return a bounded page and exact event cursor for one retained run."""

    items: tuple[RunTraceEvent, ...]
    next_after: int | None


async def trace(
    events: Events, run_id: str, *, after: int = 0, limit: int = 100
) -> RunTracePage:
    """Read a bounded owner-safe timeline projection for one exact run."""
    if re.fullmatch(r"[0-9a-f]{32}", run_id) is None:
        raise HarnessError("执行记录标识无效")
    if after < 0 or not 1 <= limit <= MAX_RUN_FACT_PAGE:
        raise HarnessError("执行记录分页范围无效")
    page = await events.for_run(run_id, after=after, limit=limit)
    items = tuple(item for event in page if (item := trace_event(event)) is not None)
    return RunTracePage(
        items=items,
        next_after=page[-1].id if len(page) == limit else None,
    )
