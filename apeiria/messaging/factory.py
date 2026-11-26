"""Construct standalone Messaging owners without exposing their classes."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from apeiria.db import DbWriteGate
from apeiria.messaging.attachments.ports import AttachmentReferences, MessageMedia
from apeiria.messaging.attachments.store import Attachments

__all__ = ["open_attachments"]


@asynccontextmanager
async def open_attachments(
    gate: DbWriteGate,
    directory: Path,
    *,
    references: AttachmentReferences,
    media: MessageMedia,
    upload_ttl_days: int = 90,
    cache_ttl_days: int = 30,
) -> AsyncGenerator[Attachments]:
    """Open one standalone attachment store and close it on exit.

    Args:
        gate: The application or CLI database write gate.
        directory: Private attachment directory owned by this store.
        references: Read-only message liveness facts.
        media: Read-only platform media source resolver.
        upload_ttl_days: Days to retain message-referenced uploads.
        cache_ttl_days: Days to retain platform media cache content.

    Yields:
        A consumer-facing attachment store.
    """
    store = Attachments(
        gate,
        directory,
        references=references,
        media=media,
        upload_ttl_days=upload_ttl_days,
        cache_ttl_days=cache_ttl_days,
    )
    try:
        yield store
    finally:
        await store.close()
