"""Verify Harness context, review, persona and retention boundaries."""

from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import func, select

from apeiria.db import Database, initialize
from apeiria.db.models import (
    AIContentRow,
    AIEventCheckpointRow,
    AIEventRow,
    AIInputRow,
    AIObservationDailyRow,
    AIRunObservationRow,
    AIRunRow,
)
from apeiria.harness import HarnessError, RunContext
from apeiria.harness.facts.retention import RUN_OBSERVATION_WINDOW_MS
from apeiria.harness.facts.runs import Runs
from apeiria.messaging import (
    ChannelKey,
    NewMessage,
)
from apeiria.messaging.messages import Messages
from apeiria.models import (
    AssistantMessage,
    GenerationRequest,
    GenerationResult,
    ModelRef,
    Text,
    Usage,
    UserMessage,
)
from tests.support.facts import facts


@pytest.fixture
async def retention_owners(tmp_path, monkeypatch) -> AsyncGenerator:
    """Own a deterministic wall clock and a migrated retention database."""
    path = tmp_path / "retention.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    clock = [1_800_000_000_000]
    monkeypatch.setattr("time.time_ns", lambda: clock[0] * 1_000_000)
    try:
        yield (
            Runs(database.gate, messages),
            facts(database.gate),
            messages,
            database,
            clock,
        )
    finally:
        await database.close()


async def _step(owners):
    """Publish one fully paired model step with a fixed request prefix."""
    runs, records, messages, _, _ = owners
    saved = (
        await messages.record(
            NewMessage(
                channel=ChannelKey(
                    platform="fixture", bot="bot", kind="private", target="alice"
                ),
                direction="in",
                sender="alice",
                sender_kind="user",
                text="hello",
            )
        )
    ).message
    await runs.admit(saved.ref)
    run = await runs.claim(saved.channel_id, RunContext())
    started = await records.steps.start_step(
        run.id,
        GenerationRequest(
            model=ModelRef(supplier="local", model="fixture"),
            messages=(UserMessage(content=(Text(text="shared prefix"),)),),
            caller="harness",
            purpose="reply",
        ),
        tools=(),
        sources=run.inputs,
    )
    await records.steps.finish_step(
        started,
        GenerationResult(
            call_id="model",
            message=AssistantMessage(content=(Text(text="internal"),)),
            finish="complete",
            usage=Usage(),
        ),
    )
    return run, started


async def test_retention_purges_run_and_keeps_daily_totals(retention_owners) -> None:
    """Release per-run identities at expiry while preserving aggregate reporting."""
    runs, _, _, database, clock = retention_owners
    run, _ = await _step(retention_owners)
    ended = await runs.finish(run.id, "silent")
    before = await runs.events.replay(run.channel_id)
    clock[0] = ended.retention_at_ms + RUN_OBSERVATION_WINDOW_MS
    await runs.recover()
    async with database.gate.read() as session:
        assert await session.get(AIRunObservationRow, run.id) is None
        aggregates = tuple(await session.scalars(select(AIObservationDailyRow)))
        content_count = len(tuple(await session.scalars(select(AIContentRow.id))))
        checkpoint = await session.get(AIEventCheckpointRow, run.channel_id)
        event_count = await session.scalar(
            select(func.count())
            .select_from(AIEventRow)
            .where(AIEventRow.channel_id == run.channel_id)
        )
        assert await session.get(AIRunRow, run.id) is None
        assert await session.get(AIInputRow, run.inputs[0].id) is None
    assert sum(row.count for row in aggregates) == 2
    assert content_count == 0
    assert checkpoint.through_seq == before.last_seq
    assert run.id not in str(checkpoint.payload)
    assert checkpoint.payload["context"] is None
    assert event_count == 0
    with pytest.raises(HarnessError):
        await runs.admit(run.inputs[0])
    after = await runs.events.replay(run.channel_id)
    assert after.last_seq == before.last_seq
    assert not after.runs and not after.inputs
