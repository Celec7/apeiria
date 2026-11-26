"""Define detached message trait projections."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from apeiria.messaging.types import ChannelKey

__all__ = ["Content", "Media", "Mention", "Projection", "ProjectionIssue", "Reply"]


class ProjectionIssue(BaseModel):
    """Identify content whose semantics are not fully covered by a projection."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    path: tuple[int, ...]
    reason: Literal[
        "unknown", "invalid", "depth", "size", "cleared", "scope", "conflict"
    ]


class Projection[T](BaseModel):
    """Distinguish known values from incomplete or unsupported interpretation."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    value: T
    state: Literal["complete", "partial", "unsupported"]
    issues: tuple[ProjectionIssue, ...] = ()


class Mention(BaseModel):
    """Describe a native mention without resolving handles or granting access."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["user", "role", "channel", "all", "here"]
    target: str | None = None
    namespace: Literal["id", "handle", "uid", "open_id"] | None = "id"
    path: tuple[int, ...] = ()


class Reply(BaseModel):
    """Locate a recorded reply within its conversation and identity namespace."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    target: str
    channel: ChannelKey
    namespace: Literal["platform", "sequence", "local"]


class Media(BaseModel):
    """Describe an existing media reference without resolving its content."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["image", "voice", "audio", "video", "file"]
    path: tuple[int, ...] = ()
    source: Literal["platform", "attachment"] = "platform"
    id: str | None = None
    url: str | None = None
    name: str | None = None
    media_type: str | None = None
    size: int | None = None
    width: int | None = None
    height: int | None = None


class Content(BaseModel):
    """Expose independent trait projections without replacing stored content."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    mentions: Projection[tuple[Mention, ...]]
    reply: Projection[Reply | None]
    media: Projection[tuple[Media, ...]]
