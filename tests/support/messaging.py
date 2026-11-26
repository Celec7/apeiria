"""Provide shared Messaging fixtures and input builders for tests."""

import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path

import pytest

from apeiria.db import Database, initialize
from apeiria.messaging import ChannelKey, NewMessage

PRIVATE_CHANNEL = ChannelKey(
    platform="webchat", bot="webchat", kind="private", target="alice"
)


@pytest.fixture
async def database(tmp_path) -> AsyncIterator[Database]:
    """Own an initialized database for Messaging tests."""
    initialize(tmp_path / "messages.sqlite")
    database = Database(tmp_path / "messages.sqlite")
    await database.open()
    try:
        yield database
    finally:
        await database.close()


def incoming_message(value: str, external_id: str | None = None) -> NewMessage:
    """Build a direct human message with the shared test channel."""
    return NewMessage(
        channel=PRIVATE_CHANNEL,
        direction="in",
        sender="alice",
        text=value,
        external_id=external_id,
    )


def wait_for_outgoing_event(path: Path, external_id: str, *, sender: str) -> None:
    """Wait for a physical output observation that bypasses native matchers."""
    deadline = time.monotonic() + 5
    with closing(sqlite3.connect(path)) as connection:
        while time.monotonic() < deadline:
            found = connection.execute(
                "SELECT 1 FROM messages m "
                "JOIN message_observations o ON o.message_id = m.id "
                "WHERE m.direction = 'out' AND m.sender_bot_confirmed "
                "AND m.sender = ? AND m.external_id = ? AND o.kind = 'event'",
                (sender, external_id),
            ).fetchone()
            if found:
                return
            time.sleep(0.01)
    pytest.fail(f"No outgoing observation for {sender}/{external_id}")
