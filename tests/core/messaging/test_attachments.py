"""Verify message ingress, attachments, history and recall."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from apeiria.db import Database, initialize
from apeiria.messaging import (
    NewMessage,
    Segment,
)
from apeiria.messaging.attachments import AttachmentError, AttachmentUnavailableError
from apeiria.messaging.attachments.store import MAX_ATTACHMENT_SIZE, Attachments
from apeiria.messaging.messages import Messages
from tests.support.messaging import PRIVATE_CHANNEL
from tests.support.messaging import database as database


@pytest.fixture
async def attachment_store(
    tmp_path,
) -> AsyncIterator[tuple[Attachments, Messages, Database]]:
    """Own one initialized database and attachment store."""
    path = tmp_path / "attachments.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    store = Attachments(
        database.gate,
        tmp_path / "files",
        references=messages,
        media=messages,
    )
    try:
        yield store, messages, database
    finally:
        await store.close()
        await database.close()


async def _chunks(*values: bytes):
    for value in values:
        yield value


async def test_attachment_dedupe_and_missing(attachment_store) -> None:
    """Share bytes while retaining independent references and metadata."""
    store, _, _ = attachment_store
    first = await store.stage(_chunks(b"same bytes"), "first.txt")
    second = await store.stage(_chunks(b"same bytes"), "second.txt")
    assert first.id != second.id
    assert first.sha256 == second.sha256
    assert (await store.read(first.id)).name == "first.txt"
    assert (await store.read(second.id)).name == "second.txt"
    async with store.open(first.id) as content:
        assert content.read() == b"same bytes"
    (store._directory / "blobs" / first.sha256).unlink()
    assert (await store.read(first.id)).id == first.id
    with pytest.raises(AttachmentError):
        async with store.open(first.id):
            pass


async def test_attachment_download_rejects_untrusted_sources(attachment_store) -> None:
    """Reject local/data/credential URLs and invalid attachment references."""
    store, messages, _ = attachment_store
    for url in (
        "file:///etc/passwd",
        "data:text/plain,secret",
        "http://user:secret@example.com/file",
    ):
        saved = await messages.record(
            NewMessage(
                channel=PRIVATE_CHANNEL,
                direction="in",
                sender="alice",
                text="",
                segments=(
                    Segment(type="image", data={"url": url, "name": "picture.png"}),
                ),
            )
        )
        with pytest.raises((AttachmentError, AttachmentUnavailableError)):
            await store.obtain(saved.message.id, (0,))
    with pytest.raises(AttachmentError, match="位置无效"):
        await store.obtain(saved.message.id, ())
    with pytest.raises(AttachmentError, match="不存在"):
        await store.obtain(saved.message.id, (99,))


async def test_attachment_download_rejects_oversize(
    attachment_store, monkeypatch
) -> None:
    """Abort a streamed attachment once it exceeds the configured byte bound."""
    store, messages, _ = attachment_store
    saved = await messages.record(
        NewMessage(
            channel=PRIVATE_CHANNEL,
            direction="in",
            sender="alice",
            text="",
            segments=(
                Segment(
                    type="image",
                    data={"url": "https://example.test/huge.png", "name": "huge.png"},
                ),
            ),
        )
    )

    @asynccontextmanager
    async def oversized(_url):
        async def chunks():
            yield b"x" * (MAX_ATTACHMENT_SIZE + 1)

        yield chunks()

    monkeypatch.setattr(
        "apeiria.messaging.attachments.store.download.stream", oversized
    )
    with pytest.raises(AttachmentError, match="32 MiB"):
        await store.obtain(saved.message.id, (0,))


async def test_attachment_cache_ttl_renews_on_open(tmp_path, monkeypatch) -> None:
    """Keep cached content while opened within its TTL, then collect after grace."""
    from contextlib import asynccontextmanager

    from apeiria.messaging.attachments.store import RETIRE_GRACE_MS

    path = tmp_path / "cache.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    clock = [1_000_000]
    store = Attachments(
        database.gate,
        tmp_path / "files",
        references=messages,
        media=messages,
        clock=lambda: clock[0],
    )
    try:
        saved = await messages.record(
            NewMessage(
                channel=PRIVATE_CHANNEL,
                direction="in",
                sender="alice",
                text="",
                segments=(
                    Segment(
                        type="image",
                        data={"url": "https://example.test/image.png"},
                    ),
                ),
            )
        )

        @asynccontextmanager
        async def stream(_url):
            async def chunks():
                yield b"\x89PNG\r\n\x1a\n" + b"image"

            yield chunks()

        monkeypatch.setattr(
            "apeiria.messaging.attachments.store.download.stream", stream
        )
        value = await store.obtain(saved.message.id, (0,))
        initial = clock[0]
        clock[0] = initial + 20 * 24 * 60 * 60 * 1000
        async with store.open(value.id):
            pass
        clock[0] = initial + 49 * 24 * 60 * 60 * 1000
        await store.collect(limit=20)
        assert (await store.read(value.id)).id == value.id
        clock[0] = initial + 51 * 24 * 60 * 60 * 1000
        await store.collect(limit=20)
        clock[0] += RETIRE_GRACE_MS + 1
        await store.collect(limit=20)
        with pytest.raises(AttachmentError):
            await store.read(value.id)
    finally:
        await store.close()
        await database.close()
