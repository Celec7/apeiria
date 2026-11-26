"""Provide shared persistence fixtures for Harness tests."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from apeiria.db import Database, initialize
from apeiria.harness.facts.runs import Runs
from apeiria.messaging import ChannelKey, Message, NewMessage, Origin
from apeiria.messaging.messages import Messages


@asynccontextmanager
async def owned(path: Path) -> AsyncGenerator:
    """Own one initialized database and its Messaging/Run owners."""
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    try:
        yield Runs(database.gate, messages), messages, database
    finally:
        await database.close()


@pytest.fixture
async def owners(tmp_path) -> AsyncGenerator:
    """Own the database and message store used by Harness tests."""
    async with owned(tmp_path / "harness.sqlite") as value:
        yield value


async def incoming(messages, value, *, target="room", origin=Origin()) -> Message:
    """Persist a user message with its configured source origin."""
    return (
        await messages.record(
            NewMessage(
                channel=ChannelKey(
                    platform="fixture", bot="bot", kind="group", target=target
                ),
                direction="in",
                sender="alice",
                sender_kind="user",
                text=value,
                origin=origin,
            )
        )
    ).message
