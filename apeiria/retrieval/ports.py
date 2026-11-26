"""Define the message facts consumed by historical retrieval."""

from typing import Literal, Protocol

from apeiria.messaging import (
    ChannelKey,
    Message,
    MessageRef,
    Recall,
    ReplyThread,
)

__all__ = ["RetrievalMessageFacts"]


class RetrievalMessageFacts(Protocol):
    """Expose only the committed message facts needed by retrieval."""

    async def resolve(self, reference: MessageRef) -> Message:
        """Read a current message after checking its complete identity."""
        ...

    async def lookup(
        self, channel_id: int, ids: tuple[int, ...]
    ) -> tuple[Message, ...]:
        """Read a bounded set of message identities in one conversation."""
        ...

    async def find(
        self, channel: ChannelKey, *, direction: Literal["in", "out"], external_id: str
    ) -> Message | None:
        """Find an external message identity without creating a conversation."""
        ...

    async def history(
        self,
        channel_id: int | None = None,
        *,
        after: int | None = None,
        before: int | None = None,
        limit: int = 100,
        query: str | None = None,
        origin_ref: str | None = None,
    ) -> tuple[Message, ...]:
        """Read chronological history or a literal text search."""
        ...

    async def recalls(
        self, channel_id: int, *, after: int = 0, limit: int = 100
    ) -> tuple[Recall, ...]:
        """Read a bounded deletion evidence page."""
        ...

    async def cursor(self) -> int:
        """Return the largest committed message identity."""
        ...

    async def reply_thread(
        self, reference: MessageRef, *, limit: int = 32
    ) -> ReplyThread:
        """Resolve a bounded tree of explicit reply links."""
        ...
