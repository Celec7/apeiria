"""Verify model catalog, protocols, retry, ledger and settings."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from apeiria.credentials import Credentials
from apeiria.db import Database, initialize
from apeiria.db.models import ModelAttemptRow, ModelCallRow
from apeiria.models import (
    GenerationRequest,
    ModelRef,
    ModelSettings,
    SupplierConfig,
    Text,
    Usage,
    UserMessage,
)
from apeiria.models.ledger import DailyFilters
from apeiria.models.ledger.records import Records
from apeiria.models.service import Models
from tests.support.models import endpoint as endpoint


@pytest.fixture
async def ledger(tmp_path) -> AsyncIterator[tuple[Models, Database]]:
    """Own a migrated database and a disabled model accounting owner."""
    path = tmp_path / "models.sqlite"
    initialize(path)
    database = Database(path)
    value = Models(
        ModelSettings(
            suppliers={
                "local": SupplierConfig(name="Local", base_url="https://example.test")
            }
        ),
        database.gate,
        Credentials(tmp_path / "credentials"),
    )
    try:
        yield value, database
    finally:
        await value.close()
        await database.close()


def _request() -> GenerationRequest:
    """Build one content-bearing request whose body must stay out of the ledger."""
    return GenerationRequest(
        model=ModelRef(supplier="local", model="chat"),
        messages=(UserMessage(content=(Text(text="private request body"),)),),
        caller="harness.reply",
        purpose="conversation",
    )


async def _settled_call(records: Records) -> str:
    """Persist one complete call with a settled supplier attempt."""
    identity = await records.begin(_request(), "upstream", "a" * 64)
    started = await records.attempt(identity, 1)
    await records.settle(
        started.id,
        "complete",
        attempt=True,
        usage=Usage(input_tokens=9, output_tokens=4),
        request_id="provider-request-id",
    )
    await records.settle(identity, "complete", usage=Usage(input_tokens=9))
    return identity


async def test_ledger_and_pruning(ledger) -> None:
    """Delete expired detail without changing daily totals or live calls."""
    service, database = ledger
    records = Records(database.gate)
    expired = await _settled_call(records)
    boundary = await _settled_call(records)
    in_progress = await records.begin(_request(), "upstream", "b" * 64)
    running_attempt = await records.attempt(in_progress, 1)
    async with database.gate.write() as session:
        old_call = await session.get(ModelCallRow, expired)
        boundary_call = await session.get(ModelCallRow, boundary)
        active_call = await session.get(ModelCallRow, in_progress)
        old_attempt = await session.scalar(
            select(ModelAttemptRow).where(ModelAttemptRow.call_id == expired)
        )
        boundary_attempt = await session.scalar(
            select(ModelAttemptRow).where(ModelAttemptRow.call_id == boundary)
        )
        assert old_call and boundary_call and active_call and old_attempt
        assert boundary_attempt
        old_call.ended_at_ms = 1_000
        old_attempt.ended_at_ms = 1_000
        boundary_call.ended_at_ms = 2_000
        boundary_attempt.ended_at_ms = 2_000
        active_call.ended_at_ms = 1_000

    today = datetime.now(UTC).date()
    before = await service.daily(DailyFilters(start_day=today, end_day=today))
    removed = await records.prune_expired(ended_before_ms=2_000, batch_size=1)
    assert removed == 1
    assert await service.call(expired) is None
    assert await service.call(boundary) is not None
    assert await service.call(in_progress) is not None
    after = await service.daily(DailyFilters(start_day=today, end_day=today))
    assert after == before
    assert await records.prune_expired(ended_before_ms=2_000) == 0
    assert running_attempt.id
