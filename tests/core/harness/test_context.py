"""Verify Harness context, review, persona and retention boundaries."""

import json
from collections.abc import AsyncGenerator

import pytest

from apeiria.db import Database, initialize
from apeiria.harness.context import context_views
from apeiria.harness.context.contexts import Contexts
from apeiria.harness.facts.runs import Runs
from apeiria.memory import MemoryWriteIntent
from apeiria.memory.service import Memories
from apeiria.messaging import (
    ChannelKey,
    Message,
    NewMessage,
    Origin,
)
from apeiria.messaging.messages import Messages
from tests.support.facts import facts


@pytest.fixture
async def context_store(tmp_path) -> AsyncGenerator:
    """Own context persistence and message authority inside one database."""
    path = tmp_path / "contexts.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    runs = Runs(database.gate, messages)
    records = facts(database.gate)
    contexts = Contexts(messages, records.materials, runs=runs)
    channel = ChannelKey(platform="fixture", bot="bot", kind="group", target="room")
    try:
        yield database, messages, runs, records, contexts, channel
    finally:
        await database.close()


async def _record(
    messages: Messages,
    channel: ChannelKey,
    text: str,
    *,
    direction: str = "in",
    origin: Origin | None = None,
    external_id: str | None = None,
) -> Message:
    """Commit one detached platform message."""
    return (
        await messages.record(
            NewMessage(
                channel=channel,
                direction=direction,
                sender="alice" if direction == "in" else "bot",
                sender_kind="user" if direction == "in" else "bot",
                text=text,
                origin=origin
                or Origin(kind="human" if direction == "in" else "unknown"),
                external_id=external_id,
            )
        )
    ).message


async def _create_memory(memories: Memories, source: Message, assertion: str) -> str:
    """Create one current group memory from a human source."""
    receipt = await memories.write(
        MemoryWriteIntent(
            intent="create",
            assertion=assertion,
            audience="groups",
            evidence=(source.ref,),
        ),
        inputs=(source.ref,),
        channel_id=source.channel_id,
        run_id=f"context-{source.id}",
    )
    assert receipt.memory_id is not None
    return receipt.memory_id


async def test_context_injects_memory_as_untrusted_material(context_store) -> None:
    """Include a current memory envelope as Harness-owned untrusted material."""
    database, messages, runs, records, _contexts, channel = context_store
    memories = Memories(database.gate, messages)
    contexts = Contexts(messages, records.materials, runs=runs, memories=memories)
    source = await _record(messages, channel, "I enjoy Kyoto matcha.")
    identity = await _create_memory(memories, source, "Alice enjoys matcha in Kyoto.")
    current = await _record(messages, channel, "Would matcha in Kyoto be nice?")
    prepared = await contexts.prepare(
        await contexts.get(current.channel_id), (current.ref,)
    )
    projection = context_views.memory_message(prepared)
    value = json.loads(projection.content[0].text)
    assert value["source"] == "harness_untrusted_memory_context"
    assert value["status"] == "complete"
    assert value["degraded"] == ["vector", "membership"]
    assert value["groups"][0]["subject"] == "person:alice"
    assert value["groups"][0]["items"][0]["id"] == identity
    assert (
        value["groups"][0]["items"][0]["assertion"] == "Alice enjoys matcha in Kyoto."
    )
    assert value["groups"][0]["items"][0]["attribution"] == "direct"
