"""Verify message ingress, attachments, history and recall."""

import asyncio

import pytest

from apeiria.messaging import (
    ChannelKey,
    MessageError,
    NewMessage,
    NewRecall,
    Observation,
)
from apeiria.messaging.messages import Messages
from apeiria.web.sse import Event, encode
from tests.support.messaging import PRIVATE_CHANNEL, incoming_message
from tests.support.messaging import database as database
from tests.support.web import PASSWORD


async def test_history_pagination_sse_and_auth(app, client) -> None:
    """Require authentication and keep both message cursors monotonic."""
    assert (await client.get("/api/messages/channels")).status_code == 401
    assert (await client.get("/api/messages/history")).status_code == 401
    assert (
        await client.get("/api/messages/updates/stream?channel_id=1")
    ).status_code == 401
    await client.post(
        "/api/auth/login", json={"username": "admin", "password": PASSWORD}
    )
    key = ChannelKey(platform="test", bot="bot", kind="private", target="user")
    recorded = [
        await app.state.runtime.messages.record(
            NewMessage(channel=key, direction="in", sender="user", text=text)
        )
        for text in ("first", "100%_literal", "last")
    ]
    channel_id = recorded[0].message.channel_id
    channels = (await client.get("/api/messages/channels?platform=test")).json()
    assert [value["id"] for value in channels] == [channel_id]
    assert channels[0]["last_seq"] == len(recorded)
    recent = (await client.get("/api/messages/history?limit=2")).json()
    assert len(recent) == 2
    previous = (
        await client.get("/api/messages/history", params={"before": recent[0]["id"]})
    ).json()
    assert previous and all(value["id"] < recent[0]["id"] for value in previous)
    assert (
        await client.get("/api/messages/history?before=1&after=0")
    ).status_code == 400
    forward = (
        await client.get(
            "/api/messages/history", params={"channel_id": channel_id, "after": 0}
        )
    ).json()
    assert {value["id"] for value in forward} == {r.message.id for r in recorded}
    for cursor in ("invalid", "-1", "9223372036854775808"):
        response = await client.get(
            "/api/messages/updates/stream",
            params={"channel_id": channel_id},
            headers={"Last-Event-ID": cursor},
        )
        assert response.status_code == 400


async def test_recall_keeps_history_and_rejects_new_causes(database) -> None:
    """Retain the original message body while revoking its reply authority."""
    messages = Messages(database.gate)
    first = (await messages.record(incoming_message("one", "one"))).message
    await messages.recall(
        NewRecall(
            channel=PRIVATE_CHANNEL,
            external_id="one",
            observation=Observation(kind="event", payload={"id": "one"}),
        )
    )
    history = await messages.history(first.channel_id)
    assert len(history) == 1
    assert history[0].id == first.id and history[0].recalled
    assert history[0].text == "one"
    response = NewMessage(
        channel=PRIVATE_CHANNEL,
        direction="out",
        sender="bot",
        text="effect",
        caused_by=first.ref,
        external_id="effect",
    )
    saved = (await messages.record(response)).message
    assert saved.caused_by == first.ref
    with pytest.raises(MessageError):
        await messages.responses((first.ref,))


async def test_sse_disconnect_and_resume() -> None:
    """Keep the recovery cursor and close the source when the client leaves."""
    closed = asyncio.Event()

    async def source():
        try:
            yield Event("message", {"text": "hello"}, "7")
        finally:
            closed.set()

    async def authenticated() -> bool:
        return True

    stream = encode(source(), authenticated=authenticated)
    try:
        frame = await anext(stream)
        assert b"id: 7\n" in frame
        assert b"hello" in frame
    finally:
        await stream.aclose()
    assert closed.is_set()
