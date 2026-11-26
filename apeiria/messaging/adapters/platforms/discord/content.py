"""Read Discord native content fields."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.content import ContentReader, ReplyRead
from apeiria.messaging.adapters.content_support import everyone, media, reply, target
from apeiria.messaging.types import Segment

if TYPE_CHECKING:
    from apeiria.messaging.types import ChannelKey


def mention(part: Segment) -> tuple[Any, ...] | None:
    """Read structured Discord mention segments without parsing text."""
    keys = {
        "mention_user": ("user_id", "user"),
        "mention_role": ("role_id", "role"),
        "mention_channel": ("channel_id", "channel"),
    }
    if part.type in keys:
        return target(part, *keys[part.type])
    return everyone() if part.type == "mention_everyone" else None


def read_media(part: Segment) -> Any:
    """Read Discord's nested attachment metadata."""
    nested = part.data.get("attachment")
    data = {**nested, **part.data} if isinstance(nested, dict) else None
    return media(part, data=data)


def read_reply(part: Segment, channel: ChannelKey) -> ReplyRead:
    """Read Discord's channel-scoped reference identity."""
    value, in_scope = reply(
        part, channel, part_type="reference", key="reference", scoped=True
    )
    return ReplyRead(value, in_scope)


READER = ContentReader(
    mention=mention,
    media=read_media,
    reply=read_reply,
)
