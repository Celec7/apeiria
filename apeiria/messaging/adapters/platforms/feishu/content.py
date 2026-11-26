"""Read Feishu native content fields."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.content import ContentReader, ReplyRead
from apeiria.messaging.adapters.content_support import everyone, media, target
from apeiria.messaging.types import Segment

if TYPE_CHECKING:
    from apeiria.messaging.types import ChannelKey


def mention(part: Segment) -> tuple[Any, ...] | None:
    """Read explicit Feishu OpenID mention segments."""
    if part.type != "at":
        return None
    value = part.data.get("user_id")
    return (
        everyone(here=value == "here")
        if isinstance(value, str) and value in {"all", "here"}
        else target(part, "user_id")
    )


def read_media(part: Segment) -> Any:
    """Read Feishu image or file keys."""
    kind = part.type
    return media(
        part,
        keys=("image_key",) if kind in {"image", "img", "photo"} else ("file_key",),
    )


def read_reply(part: Segment, channel: ChannelKey) -> ReplyRead:
    """Preserve an explicit reply segment as incomplete when no field is known."""
    del part, channel
    return ReplyRead()


READER = ContentReader(
    mention=mention,
    media=read_media,
    reply=read_reply,
)
