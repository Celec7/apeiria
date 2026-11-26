"""Verify Harness admission, execution, runtime, attention and retention."""

import asyncio

import pytest

from apeiria.db import Database, initialize
from apeiria.harness import (
    AttentionPolicy,
    HarnessError,
    InputsAssessed,
    Opportunity,
)
from apeiria.harness.attention.service import Attention
from apeiria.harness.personas.service import Personas
from apeiria.harness.types import (
    PersonaConflictError,
    PersonaDraft,
)
from apeiria.messaging import (
    ChannelKey,
)
from tests.support.harness import incoming
from tests.support.harness import owners as owners
from tests.support.harness_attention import clock as clock
from tests.support.harness_attention import disposition
from tests.support.harness_runner import runtime as runtime
from tests.support.harness_runner import watchdog_runtime as watchdog_runtime

GROUP = ChannelKey(platform="onebot", bot="bot", kind="group", target="room")


async def test_attention_capacity_refill_and_cooldown(owners, clock) -> None:
    """Charge one opportunity once and refill only after real time passes."""
    runs, messages, database = owners
    attention = Attention(database.gate, messages)
    policy = AttentionPolicy(
        talkativeness=1,
        minimum_interval_seconds=0,
        reply_cooldown_seconds=0,
    )
    first = await incoming(messages, "first attention")
    await runs.admit(first.ref, cue="ambient")
    attempts = await asyncio.gather(
        *(attention.begin("a" * 32, (first.ref,), 0, policy) for _ in range(3))
    )
    assert all(value == attempts[0] for value in attempts)
    opportunity = attempts[0]
    assert isinstance(opportunity, Opportunity)
    assert opportunity.started.balance == 0 and opportunity.started.charged
    second = await incoming(messages, "arrived during judgment")
    await runs.admit(second.ref, cue="ambient")
    with pytest.raises(HarnessError):
        await attention.begin("b" * 32, (second.ref,), 0, policy)
    await runs.assess(disposition(opportunity, "failed"))
    closed = await attention.begin("a" * 32, (first.ref,), 0, policy)
    assert closed.outcome == "failed"
    clock[0] += 10_000
    paced = await attention.begin("b" * 32, (second.ref,), 0, policy)
    assert isinstance(paced, InputsAssessed) and paced.outcome == "paced"
    assert paced.code == "attention_quota"
    assert await attention.begin("b" * 32, (second.ref,), 0, policy) == paced
    clock[0] += 50_000
    third = await incoming(messages, "new opportunity after refill")
    await runs.admit(third.ref, cue="ambient")
    next_opportunity = await attention.begin("c" * 32, (third.ref,), 0, policy)
    assert isinstance(next_opportunity, Opportunity)
    assert next_opportunity.started.balance == 0
    state = await runs.events.replay(first.channel_id)
    assert len(state.opportunities) == 2
    assert state.opportunities[0].outcome == "failed"


async def test_persona_default_snapshot_and_revision(tmp_path) -> None:
    """Keep a stable default snapshot while rejecting a stale selection writer."""
    path = tmp_path / "personas.sqlite"
    initialize(path)
    database = Database(path)
    try:
        personas = Personas(database.gate)
        default = await personas.default()
        assert default.id == "default"
        first = await personas.default_selection()
        alternative = await personas.create(
            PersonaDraft(title="Quiet", body="Listen before answering.")
        )
        selected = await personas.set_default(
            alternative.id, expected_revision=first.revision
        )
        assert selected.persona == alternative
        assert selected.revision == first.revision + 1
        with pytest.raises(PersonaConflictError):
            await personas.set_default("default", expected_revision=first.revision)
        assert await personas.default_selection() == selected
    finally:
        await database.close()
