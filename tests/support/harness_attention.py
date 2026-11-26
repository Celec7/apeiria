"""Build attention facts and virtual time for Harness tests."""

import pytest

from apeiria.harness.attention.service import Attention
from apeiria.harness.types import AttentionPolicy, InputsAssessed, Opportunity
from tests.support.harness import incoming


@pytest.fixture
def clock(monkeypatch) -> list[int]:
    """Advance wall time directly without sleeps or reordering events."""
    value = [1_800_000_000_000]
    monkeypatch.setattr("time.time_ns", lambda: value[0] * 1_000_000)
    return value


def disposition(opportunity: Opportunity, outcome="declined") -> InputsAssessed:
    """Close the reserved sources without fabricating a public response."""
    return InputsAssessed(
        assessment_id=opportunity.started.assessment_id,
        inputs=opportunity.started.inputs,
        generation=opportunity.started.generation,
        outcome=outcome,
        code="fixture",
    )


async def opportunity(owners, identity="a", *, target="room") -> Opportunity:
    """Reserve a persisted user message before declaring a model request."""
    runs, messages, database = owners
    message = await incoming(messages, "hello", target=target)
    await runs.admit(message.ref, cue="ambient")
    return await Attention(database.gate, messages).begin(
        identity * 32,
        (message.ref,),
        0,
        AttentionPolicy(talkativeness=1, minimum_interval_seconds=0),
    )
