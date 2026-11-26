"""Define the message facts consumed by memory operations."""

from typing import Literal, Protocol

from apeiria.messaging import (
    Channel,
    ChannelKey,
    ChannelKind,
    MemberDirectory,
    Message,
    Recall,
)

__all__ = ["MemoryMessageFacts"]


class MemoryMessageFacts(Protocol):
    """Expose only the committed message and conversation facts used by memory."""

    async def get_channel(self, channel_id: int) -> Channel | None:
        """Read a conversation without creating it."""
        ...

    async def channels(
        self,
        platform: str | None = None,
        *,
        bot: str | None = None,
        kind: ChannelKind | None = None,
        target: str | None = None,
        parent: str | None = None,
        after: int = 0,
        limit: int = 100,
    ) -> tuple[Channel, ...]:
        """Read a bounded conversation page."""
        ...

    async def members(
        self, channel: Channel, *, fresh: bool = False
    ) -> MemberDirectory:
        """Read the bounded current member snapshot for one conversation."""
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

    async def recalls(
        self, channel_id: int, *, after: int = 0, limit: int = 100
    ) -> tuple[Recall, ...]:
        """Read a bounded deletion evidence page."""
        ...

    async def get(self, message_id: int) -> Message | None:
        """Read one persisted message by identity."""
        ...
