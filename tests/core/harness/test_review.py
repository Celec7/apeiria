"""Verify Harness context, review, persona and retention boundaries."""

import json
import time
from typing import Literal

import pytest
from pydantic import BaseModel, Field

from apeiria.harness.tools import (
    Invocation,
    ReviewError,
    ReviewObservation,
    ReviewReport,
    ToolContext,
    ToolOutput,
    Tools,
)
from apeiria.messaging import (
    Channel,
)
from apeiria.models import (
    ToolCall,
)
from tests.support.raw_tools import register as register_raw
from tests.support.tool_context import run_tools


class _Args(BaseModel):
    """Require a positive count for a reviewed fixture action."""

    count: int = Field(gt=0)


class _Recorded:
    """Observe review and execution boundaries without replacing tool execution."""

    def __init__(self) -> None:
        self.starts: list[Invocation] = []
        self.reviews: list[tuple[Invocation, ReviewReport]] = []
        self.order: list[str] = []
        self.results: list[object] = []

    async def reviewed(self, invocation: Invocation, report: ReviewReport) -> str:
        self.reviews.append((invocation, report))
        self.order.append("reviewed")
        return "a" * 64

    async def started(self, invocation: Invocation) -> None:
        self.starts.append(invocation)
        self.order.append("started")

    async def finished(self, execution: object) -> None:
        self.results.append(execution)
        self.order.append("finished")


async def _allow(_invocation, _context) -> Literal["allow"]:
    return "allow"


@pytest.mark.parametrize("review_kind", ["absent", "deny", "error", "revoke", "allow"])
async def test_tool_review_denies_before_execution(review_kind) -> None:
    """Prevent missing approval, permission revocation and review errors from acting."""
    calls = []
    reviewed = []
    revoked = False

    async def action(args: _Args, bound: ToolContext) -> ToolOutput:
        calls.append((args.count, bound.call_id))
        return ToolOutput()

    async def policy(_invocation, _context) -> Literal["allow", "deny"]:
        return "deny" if revoked else "allow"

    async def review(
        invocation: Invocation, declaration, _context: ToolContext
    ) -> ReviewReport:
        nonlocal revoked
        reviewed.append(
            (
                json.loads(invocation.arguments),
                declaration.name,
                declaration.description,
            )
        )
        if review_kind == "error":
            reason = "review unavailable"
            raise ReviewError(reason)
        revoked = review_kind == "revoke"
        return ReviewReport(
            decision="deny" if review_kind == "deny" else "allow",
            reason="decision",
            call_id="review-call",
            request={"arguments": json.loads(invocation.arguments)},
        )

    tools = Tools()
    register_raw(
        tools,
        "apeiria",
        "action",
        description="act",
        parameters=_Args,
        handler=action,
        effects="action",
        review=True,
    )
    batch = (await tools.snapshot(["apeiria"])).prepare(
        (ToolCall(id="actual", name="action", arguments='{"count":"2"}'),)
    )
    recorder = _Recorded()
    context = _tool_context()
    result = await run_tools(
        tools,
        recorder,
        policy,
        context,
        batch,
        reviewer=None if review_kind == "absent" else review,
    )
    if review_kind == "allow":
        assert calls == [(2, "actual")]
        assert result.executions[0].output.status == "success"
    else:
        assert not calls and not recorder.starts
        assert result.executions[0].output.status == "not_executed"
    if reviewed:
        assert reviewed == [({"count": 2}, "action", "act")]
    observation = recorder.results[0].review
    assert isinstance(observation, ReviewObservation)
    assert len(recorder.reviews) == 1
    assert observation.material_ref == "a" * 64
    if review_kind in {"allow", "revoke"}:
        assert observation.decision == "allow"
    elif review_kind == "deny":
        assert observation.decision == "deny"
    else:
        assert observation.decision == "failed"


def _tool_context() -> ToolContext:
    """Build one real channel address and finite deadline for review execution."""
    from tests.support.tool_context import context as tool_context

    return tool_context(
        run_id="run",
        call_id="bound-by-executor",
        channel=Channel(
            id=1,
            last_seq=1,
            platform="fixture",
            bot="bot",
            kind="private",
            target="alice",
        ),
        inputs=(),
        deadline=time.monotonic() + 30,
    )
