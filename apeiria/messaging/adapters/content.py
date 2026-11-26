"""Describe native content readers owned by one platform package."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from apeiria.messaging.traits.types import Media, Mention
from apeiria.messaging.types import ChannelKey, Segment

if TYPE_CHECKING:
    from nonebot.adapters import Bot
    from pydantic import JsonValue

    from apeiria.messaging.types import Channel

type ReplyNamespace = Literal["platform", "sequence", "local"]


@dataclass(frozen=True, slots=True)
class ReplyRead:
    """Carry one native reply target and its explicit scope result."""

    target: str | None = None
    in_scope: bool = True


@dataclass(frozen=True, slots=True)
class ContentReader:
    """Bundle one platform's read-only segment interpretations."""

    mention: Callable[[Segment], tuple[Mention, ...] | None] | None = None
    media: Callable[[Segment], Media | None] | None = None
    reply: Callable[[Segment, ChannelKey], ReplyRead] | None = None
    reply_namespace: ReplyNamespace = "platform"
    children: Callable[[Segment], JsonValue] | None = None
    mention_all: Callable[[Bot, Channel], Awaitable[str | None]] | None = None


__all__ = ["ContentReader", "ReplyNamespace", "ReplyRead"]
