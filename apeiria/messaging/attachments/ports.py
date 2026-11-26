"""Define internal read-only collaborator ports used by attachment ownership."""

from collections.abc import Collection
from typing import Protocol

from .types import MediaSource

__all__ = ["AttachmentReferences", "MessageMedia"]


class AttachmentReferences(Protocol):
    """Read liveness facts owned by Messaging without exposing its tables."""

    async def latest_reference_times(self, ref_ids: Collection[str]) -> dict[str, int]:
        """Return the latest non-cleared message time for each referenced attachment."""
        ...

    async def live_message_ids(self, message_ids: Collection[int]) -> frozenset[int]:
        """Return messages that still exist and are not cleared."""
        ...


class MessageMedia(Protocol):
    """Resolve one persisted message segment into a platform media source."""

    async def media_source(self, message_id: int, path: tuple[int, ...]) -> MediaSource:
        """Read one bounded media source without downloading it."""
        ...
