"""Stream owned file content with cleanup on every response exit."""

from collections.abc import Iterator
from typing import Protocol
from urllib.parse import quote

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send


class Readable(Protocol):
    """Describe content that owns its read handle."""

    def iter_chunks(self, size: int = 65536) -> Iterator[bytes]:
        """Yield bounded chunks until EOF."""
        ...

    def close(self) -> None:
        """Release the owned handle."""
        ...


def _headers(name: str, size: int, *, inline: bool) -> dict[str, str]:
    """Build stable download headers for owned content."""
    disposition = "inline" if inline else "attachment"
    return {
        "Content-Length": str(size),
        "Content-Disposition": f"{disposition}; filename*=UTF-8''"
        f"{quote(name, safe='')}",
        "Content-Security-Policy": "sandbox; default-src 'none'",
    }


class FileResponse(StreamingResponse):
    """Close owned content after native streaming has stopped reading it."""

    def __init__(
        self,
        content: Readable,
        *,
        name: str,
        size: int,
        media_type: str = "application/octet-stream",
        inline: bool = False,
    ) -> None:
        """Bind trusted metadata and owned content to one response."""
        self._content = content
        super().__init__(
            self._chunks(),
            media_type=media_type,
            headers=_headers(name, size, inline=inline),
        )

    def _chunks(self) -> Iterator[bytes]:
        """Use bounded reads and response backpressure."""
        yield from self._content.iter_chunks()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Close content after success, disconnect or transport failure."""
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._content.close()
