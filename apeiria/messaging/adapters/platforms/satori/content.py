"""Read Satori native content fields."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.content import ContentReader, ReplyRead
from apeiria.messaging.adapters.content_support import (
    everyone,
    media,
    reply,
    target,
)
from apeiria.messaging.types import Segment

if TYPE_CHECKING:
    from apeiria.messaging.types import ChannelKey


def mention(part: Segment) -> tuple[Any, ...] | None:
    """Preserve Satori user, role, channel and broadcast scopes."""
    if part.type == "sharp":
        return target(part, "id", "channel")
    if part.type != "at":
        return None
    scope = part.data.get("type")
    if isinstance(scope, str) and scope in {"all", "here"}:
        return everyone(here=scope == "here")
    if "id" in part.data:
        return target(part, "id")
    return target(part, "role", "role")


def read_media(part: Segment) -> Any:
    """Read Satori's explicit source URL."""
    return media(part, urls=("src",))


def read_reply(part: Segment, channel: ChannelKey) -> ReplyRead:
    """Read Satori's explicit quote identity."""
    value, in_scope = reply(part, channel, part_type="quote", key="id")
    return ReplyRead(value, in_scope)


def children(part: Segment) -> Any:
    """Read Satori's protocol-defined nested children."""
    return part.data.get("children")


READER = ContentReader(
    mention=mention,
    media=read_media,
    reply=read_reply,
    children=children,
)
