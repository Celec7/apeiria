"""Define the WebChat surface consumed by management routes."""

from typing import Protocol

from apeiria.webchat.types import (
    Conversation,
    Dispatch,
    NewConversation,
    Send,
    Sent,
)

__all__ = ["ChatService"]


class ChatService(Protocol):
    """Expose conversation reads and submissions without adapter lifecycle."""

    async def create(self, definition: NewConversation) -> Conversation:
        """Create or reconcile one conversation definition."""
        ...

    async def get(self, conversation_id: str) -> Conversation | None:
        """Read one conversation without creating it."""
        ...

    async def from_channels(
        self, channel_ids: tuple[int, ...]
    ) -> tuple[Conversation, ...]:
        """Resolve names for one bounded channel page."""
        ...

    async def conversations(
        self,
        *,
        after: str = "",
        limit: int = 100,
        kind: str | None = None,
        target: str | None = None,
        archived: bool = False,
        query: str = "",
    ) -> tuple[Conversation, ...]:
        """List one bounded conversation page."""
        ...

    async def rename(self, conversation_id: str, name: str) -> Conversation:
        """Change one conversation title."""
        ...

    async def set_archived(
        self, conversation_id: str, *, archived: bool
    ) -> Conversation:
        """Change one conversation archive state."""
        ...

    async def send(self, request: Send) -> Sent:
        """Persist and claim one native input submission."""
        ...

    async def dispatches(self, message_ids: tuple[int, ...]) -> tuple[Dispatch, ...]:
        """Read dispatch outcomes for one bounded message page."""
        ...
