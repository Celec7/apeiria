"""Verify Harness admission, execution, runtime, attention and retention."""

from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import text as sql

from apeiria.db import Database, initialize
from apeiria.memory import MemoryWriteIntent
from apeiria.memory.service import Memories
from apeiria.messaging import (
    ChannelKey,
    MemberDirectory,
    MemberProfile,
    Message,
    NewMessage,
)
from apeiria.messaging.messages import Messages
from tests.support.harness import owners as owners
from tests.support.harness_attention import clock as clock
from tests.support.harness_runner import runtime as runtime
from tests.support.harness_runner import watchdog_runtime as watchdog_runtime

GROUP = ChannelKey(platform="onebot", bot="bot", kind="group", target="room")


async def _members(_channel) -> MemberDirectory:
    """Return one complete known group membership for memory erasure."""
    return MemberDirectory(
        available=True,
        complete=True,
        members=(MemberProfile(id="alice"), MemberProfile(id="bob")),
    )


@pytest.fixture
async def memory_store(tmp_path) -> AsyncGenerator:
    """Own one initialized database with public Messaging and Memory owners."""
    path = tmp_path / "erase.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate, member_reader=_members)
    memories = Memories(database.gate, messages)
    try:
        yield memories, messages, database
    finally:
        await database.close()


async def _record(messages, sender: str, text: str, external_id: str) -> Message:
    """Persist one human source message."""
    return (
        await messages.record(
            NewMessage(
                channel=GROUP,
                direction="in",
                sender=sender,
                sender_kind="user",
                text=text,
                external_id=external_id,
            )
        )
    ).message


async def _create(memories, source, assertion: str, *, supersedes=None) -> str:
    """Create or supersede one memory from an existing source message."""
    intent = "supersede" if supersedes is not None else "create"
    receipt = await memories.write(
        MemoryWriteIntent(
            intent=intent,
            target_memory_id=supersedes,
            assertion=assertion,
            audience="groups",
            evidence=(source.ref,),
        ),
        inputs=(source.ref,),
        channel_id=source.channel_id,
        run_id=f"run-{source.id}-{intent}",
    )
    assert receipt.memory_id is not None
    return receipt.memory_id


async def test_memory_erasure_and_index_delete(memory_store) -> None:
    """Erase content, evidence and vectors while retaining lifecycle facts."""
    memories, messages, database = memory_store
    old = await _record(messages, "alice", "I collect maps.", "erase-1")
    new = await _record(messages, "alice", "I collect atlases.", "erase-2")
    first = await _create(memories, old, "Alice collects maps.")
    second = await _create(memories, new, "Alice collects atlases.", supersedes=first)
    receipt = await memories.erase(
        first,
        inputs=(new.ref,),
        channel_id=new.channel_id,
        run_id="erase-run",
    )
    assert receipt.status == "erased"
    async with database.gate.read() as session:
        rows = (
            await session.execute(
                sql(
                    "SELECT id, assertion, lifecycle, currency FROM memory_items "
                    "WHERE id IN (:first, :second) ORDER BY id"
                ),
                {"first": first, "second": second},
            )
        ).all()
        evidence = await session.scalar(
            sql("SELECT count(*) FROM memory_evidence WHERE memory_id IN (:a, :b)"),
            {"a": first, "b": second},
        )
        vectors = await session.scalar(
            sql("SELECT count(*) FROM memory_vectors WHERE memory_id IN (:a, :b)"),
            {"a": first, "b": second},
        )
        tombstones = await session.scalar(
            sql("SELECT count(*) FROM memory_tombstones WHERE target_kind = 'memory'")
        )
    assert {row.assertion for row in rows} == {""}
    assert {row.lifecycle for row in rows} == {"erased"}
    assert {row.currency for row in rows} == {"current", "superseded"}
    assert evidence == 0 and vectors == 0
    assert tombstones == 2
