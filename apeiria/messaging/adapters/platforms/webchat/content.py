"""Read WebChat persisted content fields."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.content import ContentReader, ReplyRead
from apeiria.messaging.adapters.content_support import media, reply, target
from apeiria.messaging.types import Segment

if TYPE_CHECKING:
    from apeiria.messaging.types import ChannelKey


def mention(part: Segment) -> tuple[Any, ...] | None:
    """Read the persisted local WebChat identity rather than its display name."""
    return target(part, "id") if part.type == "at" else None


def read_media(part: Segment) -> Any:
    """Read the local attachment namespace without turning it into a URL."""
    return media(part, keys=("id",), urls=(), source="attachment")


def read_reply(part: Segment, channel: ChannelKey) -> ReplyRead:
    """Read WebChat's local reply identity."""
    value, in_scope = reply(part, channel, part_type="reply", key="id")
    return ReplyRead(value, in_scope)


READER = ContentReader(
    mention=mention,
    media=read_media,
    reply=read_reply,
    reply_namespace="local",
)
