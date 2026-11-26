"""Verify message ingress, attachments, history and recall."""

import asyncio
from uuid import uuid4

import pytest

from apeiria.db import Database, initialize
from apeiria.messaging import (
    MessageConflictError,
    NewMessage,
    Segment,
)
from apeiria.messaging.attachments.store import Attachments
from apeiria.messaging.messages import Messages
from apeiria.webchat import Chat, NewConversation, Send
from tests.support.messaging import PRIVATE_CHANNEL, incoming_message
from tests.support.messaging import database as database


async def test_ingress_idempotent_message_facts(database) -> None:
    """Share identity with a duplicate without consuming another sequence."""
    messages = Messages(database.gate)
    first, duplicate = await asyncio.gather(
        messages.record(incoming_message("hello", "platform-1")),
        messages.record(incoming_message("hello", "platform-1")),
    )
    assert first.created != duplicate.created
    assert first.message == duplicate.message
    assert first.message.seq == 1
    with pytest.raises(MessageConflictError):
        await messages.record(incoming_message("changed", "platform-1"))
    second = await messages.record(incoming_message("next", "platform-2"))
    assert second.message.seq == 2
    outgoing = await messages.record(
        NewMessage(
            channel=PRIVATE_CHANNEL,
            direction="out",
            sender="webchat",
            text="reply",
            external_id="platform-1",
        )
    )
    assert outgoing.message.seq == 3
    assert len(await messages.channels()) == 1


async def test_structured_parts_are_part_of_idempotency(database) -> None:
    """Preserve native segments and reject a conflicting duplicate body."""
    messages = Messages(database.gate)
    parts = (
        Segment(type="at", data={"qq": "123"}),
        Segment(
            type="image",
            data={"file": "image-reference", "url": "https://example.test/image"},
        ),
    )
    request = incoming_message("", "image-1").model_copy(update={"segments": parts})
    first = await messages.record(request)
    assert not (await messages.record(request)).created
    with pytest.raises(MessageConflictError):
        await messages.record(request.model_copy(update={"segments": parts[:1]}))
    assert (await messages.get(first.message.id)).segments == parts
    assert (await messages.history(first.message.channel_id))[0] == first.message
    assert (await messages.record(incoming_message("next"))).message.seq == 2


async def test_webchat_request_id_is_idempotent(tmp_path) -> None:
    """Make concurrent and repeated request IDs resolve to one message."""
    path = tmp_path / "webchat.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    attachments = Attachments(
        database.gate,
        tmp_path / "attachments",
        references=messages,
        media=messages,
    )
    received = []

    async def receive(message) -> None:
        received.append(message.id)

    chat = Chat(database.gate, messages, attachments, receive)
    await chat.start()
    try:
        await chat.create(NewConversation(id="alice", name="Alice"))
        request = Send(conversation_id="alice", request_id=uuid4(), text="hello")
        first, second = await asyncio.gather(chat.send(request), chat.send(request))
        assert first.message.id == second.message.id
        with pytest.raises(MessageConflictError):
            await chat.send(request.model_copy(update={"text": "changed"}))
        await chat.close()
        assert (await chat.result(first.message.id)).status == "processed"
        assert received == [first.message.id]
        assert len(await messages.history(after=0)) == 1
    finally:
        await chat.close()
        await database.close()
