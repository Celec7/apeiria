"""Write private application files atomically under cooperative process locks."""

import fcntl
import os
import tempfile
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO


@contextmanager
def locked(path: Path, *, blocking: bool = True) -> Generator[int]:
    """Hold a stable sibling lock while inspecting or changing a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield handle.fileno()
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write(path: Path, content: bytes, *, replace: bool) -> None:
    """Atomically publish private bytes, optionally refusing an existing path.

    Args:
        path: Destination in an existing or newly created parent directory.
        content: Complete file contents.
        replace: Whether an existing destination may be replaced.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            Path(temporary).replace(path)
        else:
            os.link(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


class OpenedFile[T]:
    """Bind detached metadata to one owned read handle."""

    def __init__(self, metadata: T, handle: BinaryIO) -> None:
        """Retain metadata and the handle this object must close."""
        self.metadata = metadata
        self._handle = handle

    @property
    def closed(self) -> bool:
        """Report whether the underlying handle has been closed."""
        return self._handle.closed

    def read(self, size: int = -1) -> bytes:
        """Read up to ``size`` bytes from the current position."""
        return self._handle.read(size)

    def iter_chunks(self, size: int = 65536) -> Iterator[bytes]:
        """Yield bounded chunks until the handle reaches EOF."""
        while chunk := self._handle.read(size):
            yield chunk

    def close(self) -> None:
        """Close the owned handle once."""
        self._handle.close()

    def __enter__(self) -> OpenedFile[T]:
        """Return this content for a synchronous context."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the handle on every synchronous exit."""
        self.close()

    async def __aenter__(self) -> OpenedFile[T]:
        """Return this content for an asynchronous context."""
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """Close the handle on every asynchronous exit."""
        self.close()
