"""Verify Harness admission, execution, runtime, attention and retention."""

import asyncio
import json
from collections.abc import AsyncGenerator

import pytest

from apeiria.db import Database, initialize
from apeiria.harness import (
    RunContext,
    Settings,
)
from apeiria.harness.facts.runs import Runs
from apeiria.harness.runtime.owners import Runtime
from apeiria.harness.runtime.service import Harness
from apeiria.harness.tools import ToolContext, ToolOutput
from apeiria.messaging import (
    ChannelKey,
)
from apeiria.messaging.messages import Messages
from apeiria.models import (
    GenerationRequest,
    GenerationResult,
    ModelRef,
    Text,
    ToolResultMessage,
)
from tests.support.harness import owners as owners
from tests.support.harness_attention import clock as clock
from tests.support.harness_runner import (
    MODEL,
    EmptyFields,
    admit,
    calls,
)
from tests.support.harness_runner import owners as runner_owners
from tests.support.harness_runner import runtime as runtime
from tests.support.harness_runner import watchdog_runtime as watchdog_runtime
from tests.support.harness_runtime import Probe
from tests.support.harness_runtime import incoming as scheduler_input
from tests.support.raw_tools import register as register_raw

GROUP = ChannelKey(platform="onebot", bot="bot", kind="group", target="room")


@pytest.fixture
async def scheduler(tmp_path) -> AsyncGenerator:
    """Own one enabled Harness whose executor waits on the fixture barrier."""
    path = tmp_path / "workers.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    runs = Runs(database.gate, messages)
    probe = Probe(runs)
    harness = Harness(
        Runtime(
            Settings(
                enabled=True,
                model=ModelRef(supplier="local", model="model"),
                debounce_seconds=0,
                max_wait_seconds=0,
            ),
            runs,
            probe,
            owners=lambda: ("apeiria",),
        )
    )
    try:
        yield harness, runs, messages, probe
    finally:
        probe.release.set()
        await harness.close()
        await database.close()


async def test_stop_cancels_run_and_keeps_later_input(scheduler) -> None:
    """Cancel one Run without consuming later conversation input."""
    harness, runs, messages, probe = scheduler
    first = await scheduler_input(messages, "active")
    await harness.submit(first)
    run = await asyncio.wait_for(probe.entered.get(), 2)
    queued = await scheduler_input(messages, "queued before stop")
    await harness.submit(queued)
    boundary = await scheduler_input(messages, "/stop")
    assert await harness.stop(boundary)
    assert (await runs.get(run.id)).status == "cancelled"
    assert await runs.pending(first.channel_id) == ()

    later = await scheduler_input(messages, "later")
    await harness.submit(later)
    next_run = await asyncio.wait_for(probe.entered.get(), 2)
    assert next_run.inputs == (later,)
    probe.release.set()
    await harness.close()


async def test_recovery_does_not_repeat_effects(scheduler) -> None:
    """Leave claimed work interrupted and resume only unclaimed input."""
    harness, runs, messages, probe = scheduler
    first = await scheduler_input(messages)
    await runs.admit(first)
    abandoned = await runs.claim(first.channel_id, RunContext())
    late = await scheduler_input(messages, "late")
    await runs.admit(late)
    await asyncio.gather(harness.start(), harness.start())
    resumed = await asyncio.wait_for(probe.entered.get(), 5)
    assert resumed.inputs == (late,)
    assert (await runs.get(abandoned.id)).status == "interrupted"
    probe.release.set()
    await harness.close()
    assert probe.completed == [resumed.id]


async def test_same_channel_serializes_and_steers(scheduler) -> None:
    """Run different channels concurrently while preserving late input per channel."""
    harness, runs, messages, probe = scheduler
    first = await scheduler_input(messages)
    await harness.submit(first)
    one = await asyncio.wait_for(probe.entered.get(), 5)
    late = await scheduler_input(messages, "late")
    await harness.submit(late)
    other = await scheduler_input(messages, target="other")
    await harness.submit(other)
    two = await asyncio.wait_for(probe.entered.get(), 5)
    assert one.channel_id != two.channel_id
    assert probe.maximum == 2
    assert [item.reference for item in await runs.pending(first.channel_id)] == [late]
    probe.release.set()
    three = await asyncio.wait_for(probe.entered.get(), 5)
    assert three.inputs == (late,)
    await harness.close()
    assert len(probe.completed) == 3
    assert harness.channels.running() == ()
    assert await runs.pending(first.channel_id) == ()


async def test_failed_background_read_can_be_started_again(runtime) -> None:
    """Settle a failed background read before allowing a second attempt."""
    from apeiria.access.service import Access
    from apeiria.harness.tools.activation import PluginPolicy

    runner, runs, records, messages, script, _, _ = runtime
    runner._execution._policy = PluginPolicy(Access(runs._gate))
    run = await admit(runs, messages)
    entered = asyncio.Event()
    release = asyncio.Event()
    attempts = 0

    async def read(_arguments: EmptyFields, _context: ToolContext) -> ToolOutput:
        nonlocal attempts
        attempts += 1
        entered.set()
        if attempts == 1:
            return ToolOutput(business="err", phase="completed")
        await release.wait()
        return ToolOutput()

    register_raw(
        runner._tools,
        "apeiria",
        "retry_read",
        description="Read asynchronously.",
        parameters=EmptyFields,
        handler=read,
        effects="read",
        background=True,
    )

    async def retry(_request: GenerationRequest) -> GenerationResult:
        await entered.wait()
        (first,) = await records.tasks.background_tasks(run.id)
        await runner._execution.tasks.wait(run.id, first.task_id, 5, None)
        return calls(("second", "retry_read", {}))

    async def cancel_and_end(request: GenerationRequest) -> GenerationResult:
        results = [
            json.loads(item.text)
            for message in request.messages
            if isinstance(message, ToolResultMessage)
            for item in message.content
            if isinstance(item, Text)
        ]
        assert results[-1]["status"] == "success"
        return calls(
            ("cancel", "cancel_tool_task", {"task_id": results[-1]["data"]["task_id"]}),
            ("end", "end_turn", {}),
        )

    script.replies.extend([calls(("first", "retry_read", {})), retry, cancel_and_end])
    assert (await runner.execute(run, MODEL, owners=runner_owners)).status == "silent"
    assert {
        task.call_id: task.status
        for task in await records.tasks.background_tasks(run.id)
    } == {"first": "failed", "second": "cancelled"}
