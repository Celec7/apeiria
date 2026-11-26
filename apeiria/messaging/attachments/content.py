"""Own opened attachment content for the duration of a context."""

from collections.abc import Iterator
from typing import BinaryIO, Protocol

from apeiria.messaging.attachments.types import Attachment

__all__ = ["AttachmentContent", "AttachmentContentContext"]

CHUNK_SIZE = 65536


class _ContentStore(Protocol):
    """Describe the owner operation required to open content."""

    async def _open(self, identity: str) -> tuple[Attachment, BinaryIO]:
        """Open one attachment identity."""
        ...


class AttachmentContent:
    """Bind verified attachment metadata to one owned file handle."""

    def __init__(self, attachment: Attachment, handle: BinaryIO) -> None:
        """Retain metadata and the handle this object must close."""
        self._attachment = attachment
        self._handle = handle

    @property
    def attachment(self) -> Attachment:
        """Return immutable metadata for the opened content."""
        return self._attachment

    @property
    def closed(self) -> bool:
        """Report whether the underlying handle has been closed."""
        return self._handle.closed

    def read(self, size: int = -1) -> bytes:
        """Read up to ``size`` bytes from the current position."""
        return self._handle.read(size)

    def iter_chunks(self, size: int = CHUNK_SIZE) -> Iterator[bytes]:
        """Yield bounded chunks until the handle reaches EOF."""
        while chunk := self._handle.read(size):
            yield chunk

    def close(self) -> None:
        """Close the owned handle once."""
        self._handle.close()

    def __enter__(self) -> AttachmentContent:
        """Return this content for a synchronous context."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the handle on every synchronous exit."""
        self.close()

    async def __aenter__(self) -> AttachmentContent:
        """Return this content for an asynchronous context."""
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """Close the handle on every asynchronous exit."""
        self.close()


class AttachmentContentContext:
    """Open one attachment only after entering its asynchronous context."""

    def __init__(self, store: _ContentStore, identity: str) -> None:
        """Bind the owner that opens content and the requested identity."""
        self._store = store
        self._identity = identity
        self._content: AttachmentContent | None = None

    async def __aenter__(self) -> AttachmentContent:
        """Open and return the owned content."""
        value, handle = await self._store._open(self._identity)
        self._content = AttachmentContent(value, handle)
        return self._content

    async def __aexit__(self, *exc_info: object) -> None:
        """Close content opened by this context."""
        if self._content is not None:
            self._content.close()
            self._content = None
