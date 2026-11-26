"""Verify that an initialized instance serves the Web and native entry points."""

import asyncio
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from apeiria import config, db
from apeiria.db import maintenance
from apeiria.messaging.attachments.store import Attachments
from apeiria.messaging.messages import Messages
from apeiria.web import app as web_app
from apeiria.webchat import Chat, NewConversation, Send
from tests.core.conftest import Instance
from tests.support.web import PASSWORD


def test_init_creates_runnable_instance(instance: Instance) -> None:
    """Create the configuration, credentials and schema exactly once."""
    snapshot = config.load(instance.config)
    assert set(snapshot.config.model_dump()) == {
        "nonebot",
        "plugins",
        "adapters",
        "apeiria",
    }
    assert instance.admin.is_file()
    schema = db.inspect(instance.database)
    assert schema.revision == schema.head
    assert instance.config.stat().st_mode & 0o777 == 0o600
    with pytest.raises(config.ConfigConflictError):
        config.initialize(instance.config)


def test_native_app_starts_and_stops(short_instance: Instance, native_server) -> None:
    """Serve health while the child process owns the instance database."""
    with native_server(short_instance.root) as address:
        response = httpx.get(f"{address}/readyz", timeout=5)
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
    assert maintenance.check(short_instance.database).ok


async def test_web_login_and_status(client) -> None:
    """Reject anonymous management access and accept one administrator session."""
    assert (await client.get("/api/status")).status_code == 401
    login = await client.post(
        "/api/auth/login", json={"username": "admin", "password": PASSWORD}
    )
    assert login.status_code == 200
    assert (await client.get("/api/auth/session")).status_code == 200
    assert (await client.post("/api/auth/logout")).status_code == 200
    assert (await client.get("/api/auth/session")).status_code == 401


async def test_webchat_message_roundtrip(tmp_path) -> None:
    """Persist one request, dispatch it once and make retries return the same fact."""
    path = tmp_path / "webchat.sqlite"
    db.initialize(path)
    database = db.Database(path)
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
        conversation = await chat.create(NewConversation(id="alice", name="Alice"))
        request = Send(conversation_id="alice", request_id=uuid4(), text="hello")
        sent = await chat.send(request)
        async with asyncio.timeout(2):
            while (  # noqa: ASYNC110 - wait for the owned dispatch task to settle.
                await chat.result(sent.message.id)
            ).status == "dispatching":
                await asyncio.sleep(0.01)
        result = await chat.result(sent.message.id)
        assert result.status == "processed"
        assert received == [sent.message.id]
        assert conversation.channel_id == sent.message.channel_id
        history = await messages.history(after=0)
        assert len(history) == 1
        assert history[0].text == "hello"
        retried = await chat.send(request)
        assert retried.message.id == sent.message.id
        assert await messages.history(after=0) == history
        assert received == [sent.message.id]
    finally:
        await chat.close()
        await database.close()


async def test_frontend_bundle_served(tmp_path, monkeypatch) -> None:
    """Serve only declared local assets from the active build."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<script type="module" src="./assets/app.js"></script>'
    )
    (dist / "assets/app.js").write_text("first")
    monkeypatch.setattr(web_app, "LOCAL_BUILD", dist)
    application = FastAPI()
    web_app.mount_assets(application, tmp_path)
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="http://test"
    ) as client:
        index = await client.get("/")
        assert index.status_code == 200
        assert "assets/app.js" in index.text
        asset = await client.get("/assets/app.js")
        assert asset.status_code == 200 and asset.text == "first"
        assert (await client.get("/assets/missing.js")).status_code == 404


def test_schema_head_and_reset(instance: Instance) -> None:
    """Retain a verified backup while installing a fresh current schema."""
    before = db.inspect(instance.database)
    result = maintenance.reset(instance.database)
    assert result.revision == before.head
    assert result.backup.revision == before.revision
    assert result.backup.path.is_file()
    assert db.inspect(instance.database).revision == before.head
    assert maintenance.check(instance.database, full=True).ok
