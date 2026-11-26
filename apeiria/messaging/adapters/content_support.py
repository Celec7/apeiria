"""Share native content field interpretation without platform dispatch."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from apeiria.messaging.adapters.base import message_id
from apeiria.messaging.traits.types import Media, Mention
from apeiria.messaging.types import Segment

if TYPE_CHECKING:
    from apeiria.messaging.types import ChannelKey

_KINDS = {
    "image": "image",
    "img": "image",
    "photo": "image",
    "voice": "voice",
    "record": "voice",
    "audio": "audio",
    "video": "video",
    "file": "file",
    "document": "file",
    "attachment": "file",
}


def target(
    part: Segment,
    key: str,
    kind: str = "user",
    namespace: str = "id",
) -> tuple[Mention, ...] | None:
    """Keep a genuine native identity or leave an incomplete segment unresolved."""
    value = message_id(part.data.get(key))
    if value is None:
        return None
    return (
        Mention.model_validate({"kind": kind, "target": value, "namespace": namespace}),
    )


def everyone(*, here: bool = False) -> tuple[Mention, ...]:
    """Represent broadcast scope without inventing a user identifier."""
    return (Mention(kind="here" if here else "all", namespace=None),)


def _url(value: object) -> str | None:
    """Accept only explicit HTTP URLs without deriving addresses from file keys."""
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    return value if parsed.scheme in {"http", "https"} and parsed.netloc else None


def _identity(value: object) -> str | None:
    """Exclude embedded bodies and local paths from opaque remote identities."""
    identity = message_id(value)
    if identity is None or identity.startswith(
        ("/", "./", "../", "~", "file:", "base64:", "data:")
    ):
        return None
    return identity


def media(
    part: Segment,
    *,
    keys: tuple[str, ...] = (),
    urls: tuple[str, ...] = ("url",),
    source: Literal["platform", "attachment"] = "platform",
    data: dict[str, Any] | None = None,
) -> Media | None:
    """Keep native media metadata without fetching or decoding bytes."""
    kind = _KINDS.get(part.type)
    if kind is None:
        return None
    value = part.data if data is None else data
    identity = next(
        (found for key in keys if (found := _identity(value.get(key))) is not None),
        None,
    )
    url = next(
        (found for key in urls if (found := _url(value.get(key))) is not None),
        None,
    )
    name = value.get("name", value.get("file_name", value.get("filename")))
    mime = value.get("media_type", value.get("content_type"))
    size = value.get("size", value.get("file_size"))
    width = value.get("width")
    height = value.get("height")
    return Media.model_validate(
        {
            "kind": kind,
            "source": source,
            "id": identity,
            "url": url,
            "name": name if isinstance(name, str) else None,
            "media_type": mime if isinstance(mime, str) else None,
            "size": size
            if isinstance(size, int) and not isinstance(size, bool) and size >= 0
            else None,
            "width": width
            if isinstance(width, int) and not isinstance(width, bool) and width >= 0
            else None,
            "height": height
            if isinstance(height, int) and not isinstance(height, bool) and height >= 0
            else None,
        }
    )


def reply(
    part: Segment,
    channel: ChannelKey,
    *,
    part_type: str,
    key: str,
    scoped: bool = False,
) -> tuple[str | None, bool]:
    """Read one reply identity and reject explicitly foreign channel scopes."""
    if part.type != part_type:
        return None, True
    if scoped:
        reference = part.data.get("reference")
        if isinstance(reference, dict):
            if not all(
                key not in reference
                or reference[key] is None
                or message_id(reference[key]) == expected
                for key, expected in (
                    ("channel_id", channel.target),
                    ("guild_id", channel.parent),
                )
            ):
                return None, False
            return message_id(reference.get("message_id")), True
        return None, True
    return message_id(part.data.get(key)), True


def quota_code(value: object) -> str | None:
    """Classify only a complete explicit OneBot remaining-quota response."""
    if not isinstance(value, dict) or not isinstance(value.get("can_at_all"), bool):
        return "mention_all_quota_unavailable"
    if not value["can_at_all"]:
        return "mention_all_permission_denied"
    remaining = (
        value.get("remain_at_all_count_for_group"),
        value.get("remain_at_all_count_for_uin"),
    )
    if any(
        isinstance(count, bool) or not isinstance(count, int) or count < 0
        for count in remaining
    ):
        return "mention_all_quota_unavailable"
    if any(count == 0 for count in remaining):
        return "mention_all_quota_exhausted"
    return None


__all__ = [
    "everyone",
    "media",
    "quota_code",
    "reply",
    "target",
]
