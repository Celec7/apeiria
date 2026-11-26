"""Verify memory visibility, reminders and retrieval scope."""

import asyncio
import time
from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import select

from apeiria.db import Database, initialize
from apeiria.db.models import ReminderOccurrenceRow, ReminderTaskRow
from apeiria.messaging import (
    ChannelKey,
    NewMessage,
    Origin,
)
from apeiria.messaging.messages import Messages
from apeiria.messaging.sender import Outbound
from apeiria.reminders.service import Reminders

GROUP = ChannelKey(platform="onebot", bot="bot", kind="group", target="room")
PRIVATE = ChannelKey(platform="onebot", bot="bot", kind="private", target="alice")


@pytest.fixture
async def reminder_store(tmp_path) -> AsyncGenerator:
    """Own an isolated reminder database and its shared messaging facts."""
    path = tmp_path / "reminders.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    channel = ChannelKey(
        platform="webchat", bot="webchat", kind="private", target="alice"
    )
    source = (
        await messages.record(
            NewMessage(
                channel=channel,
                direction="in",
                sender="alice",
                sender_kind="user",
                text="Remind me later.",
                external_id="source",
            )
        )
    ).message
    sent = asyncio.Event()
    calls: list[Origin] = []

    async def sender(_channel, _text, origin, _reference=None) -> Outbound:
        calls.append(origin)
        sent.set()
        return Outbound(status="sent", code="history_unavailable")

    reminders = Reminders(database.gate, messages, sender)
    try:
        yield database, messages, reminders, source, sent, calls
    finally:
        await reminders.close()
        await database.close()


async def _wait_for_completion(database: Database, task_id: str) -> tuple:
    """Wait until the durable task and occurrence reflect sender completion."""
    async with asyncio.timeout(2):
        while True:
            async with database.gate.read() as session:
                task = await session.get(ReminderTaskRow, task_id)
                occurrence = await session.scalar(
                    select(ReminderOccurrenceRow).where(
                        ReminderOccurrenceRow.task_id == task_id
                    )
                )
                if task is not None and task.state == "completed":
                    assert occurrence is not None
                    return (
                        task.state,
                        occurrence.state,
                        occurrence.result_code,
                        occurrence.id,
                    )
            await asyncio.sleep(0.01)


async def test_due_reminder_is_settled_once_after_persisted_claim(
    reminder_store,
) -> None:
    """Persist the occurrence before sending and retain accepted status."""
    database, _, reminders, source, sent, calls = reminder_store
    created = await reminders.create(
        source.ref, int(time.time() * 1000) + 60_000, "Check the kettle"
    )
    async with database.gate.write() as session:
        task = await session.get(ReminderTaskRow, created.id)
        occurrence = await session.scalar(
            select(ReminderOccurrenceRow).where(
                ReminderOccurrenceRow.task_id == created.id
            )
        )
        assert task is not None and occurrence is not None
        task.due_at_ms = int(time.time() * 1000) - 100
        occurrence.due_at_ms = task.due_at_ms
    await reminders.start()
    await asyncio.wait_for(sent.wait(), timeout=2)
    (
        task_state,
        occurrence_state,
        result_code,
        occurrence_id,
    ) = await _wait_for_completion(database, created.id)
    assert calls == [
        Origin(
            kind="plugin",
            plugin="apeiria.plugins.reminders",
            ref=occurrence_id,
        )
    ]
    assert (task_state, occurrence_state, result_code) == (
        "completed",
        "sent",
        "history_unavailable",
    )
