"""Read OneBot V12 native content fields."""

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
    """Read OneBot V12's explicit user and broadcast segments."""
    if part.type == "mention_all":
        return everyone()
    return target(part, "user_id") if part.type == "mention" else None


def read_media(part: Segment) -> Any:
    """Read OneBot V12 media using its explicit file identifier."""
    return media(part, keys=("file_id",))


def read_reply(part: Segment, channel: ChannelKey) -> ReplyRead:
    """Read OneBot V12's explicit reply identifier."""
    value, in_scope = reply(part, channel, part_type="reply", key="message_id")
    return ReplyRead(value, in_scope)


def children(part: Segment) -> Any:
    """Read OneBot forwarded-node content when explicitly present."""
    return part.data.get("content") if part.type == "node" else None


READER = ContentReader(
    mention=mention,
    media=read_media,
    reply=read_reply,
    children=children,
)
