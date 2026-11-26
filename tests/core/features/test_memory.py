"""Verify memory visibility, reminders and retrieval scope."""

from collections.abc import AsyncGenerator

import pytest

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

GROUP = ChannelKey(platform="onebot", bot="bot", kind="group", target="room")
PRIVATE = ChannelKey(platform="onebot", bot="bot", kind="private", target="alice")


async def _members(channel) -> MemberDirectory:
    del channel
    return MemberDirectory(
        available=True,
        complete=True,
        members=(MemberProfile(id="alice"), MemberProfile(id="bob")),
    )


@pytest.fixture
async def memory_store(tmp_path) -> AsyncGenerator:
    """Own a memory-capable messaging database with a known group roster."""
    path = tmp_path / "memory.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate, member_reader=_members)
    memories = Memories(database.gate, messages)
    try:
        yield memories, messages, database
    finally:
        await database.close()


async def _record(
    messages: Messages,
    channel: ChannelKey,
    sender: str,
    text: str,
    external_id: str,
) -> Message:
    return (
        await messages.record(
            NewMessage(
                channel=channel,
                direction="in",
                sender=sender,
                sender_kind="user",
                text=text,
                external_id=external_id,
            )
        )
    ).message


async def _create(
    memories: Memories,
    messages: Messages,
    channel: ChannelKey,
    sender: str,
    assertion: str,
    external_id: str,
    *,
    audience: str = "groups",
    evidence: tuple[Message, ...] | None = None,
) -> str:
    sources = evidence or (
        await _record(messages, channel, sender, assertion, external_id),
    )
    receipt = await memories.write(
        MemoryWriteIntent(
            intent="create",
            subject="person",
            attribution="direct",
            assertion=assertion,
            audience=audience,
            evidence=tuple(source.ref for source in sources),
        ),
        inputs=tuple(source.ref for source in sources),
        channel_id=sources[0].channel_id,
        run_id=f"run-{external_id}",
    )
    assert receipt.memory_id is not None
    return receipt.memory_id


async def test_group_reads_never_expose_private_memories(memory_store) -> None:
    """Keep private memories out of groups and conversation memories out of private."""
    memories, messages, _ = memory_store
    source = await _record(messages, GROUP, "alice", "I like tea.", "visibility-1")
    private_id = await _create(
        memories,
        messages,
        GROUP,
        "alice",
        "Alice secretly likes tea.",
        "visibility-1",
        audience="private",
        evidence=(source,),
    )
    conversation_id = await _create(
        memories,
        messages,
        GROUP,
        "alice",
        "The room likes tea.",
        "visibility-2",
        audience="conversation",
    )
    group_pack = await memories.search(
        "tea", inputs=(source.ref,), channel_id=source.channel_id
    )
    private_source = await _record(
        messages, PRIVATE, "alice", "Private tea.", "v-private"
    )
    private_pack = await memories.search(
        "tea", inputs=(private_source.ref,), channel_id=private_source.channel_id
    )
    assert private_id not in {item.id for item in group_pack.items}
    assert conversation_id in {item.id for item in group_pack.items}
    assert private_id in {item.id for item in private_pack.items}
    assert conversation_id not in {item.id for item in private_pack.items}
