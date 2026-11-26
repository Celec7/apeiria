"""Describe bounded history, trace and member query arguments and results."""

from typing import Literal

from pydantic import Field, JsonValue

from apeiria.harness.types import Value
from apeiria.messaging import MessageRef

MAX_TRACE_TEXT = 4096
MAX_MEMBER_MATCHES = 5


class SearchHistory(Value):
    """Select a bounded keyword search within the trusted current channel."""

    query: str = Field(min_length=1, max_length=256)
    limit: int = Field(default=5, ge=1, le=5)


class AnalyzeHistory(Value):
    """Choose explicit terms or discover bounded terms from current input."""

    query: str | None = Field(default=None, min_length=1, max_length=256)


class ReadHistory(Value):
    """Select a bounded character range from a current persisted message."""

    reference: MessageRef
    start: int = Field(default=0, ge=0)
    length: int = Field(default=4096, ge=1, le=4096)


class TraceThread(Value):
    """Trace a bounded number of explicit reply ancestors."""

    reference: MessageRef
    max_depth: int = Field(default=3, ge=1, le=8)


class InspectMember(Value):
    """Find a member in the current group's native member directory."""

    query: str = Field(min_length=1, max_length=256)


class SenderDetails(Value):
    """Describe the persisted sender identity and role of one message."""

    id: str
    name: str | None = None
    nickname: str | None = None
    platform_role: str | None = None
    title: str | None = None
    identity_class: Literal["confirmed_bot", "normal"]
    agent_role: AgentRole | None = None


class MessageTraits(Value):
    """Preserve mention, media and invalidation facts for one message."""

    has_mentions: tuple[str, ...]
    has_media: tuple[dict[str, JsonValue], ...]
    is_recalled: bool
    is_cleared: bool
    traits_complete: bool


class HistoryMessageRead(Value):
    """Return one bounded range from a persisted current-conversation message."""

    reference: MessageRef
    sender_details: SenderDetails
    message_traits: MessageTraits
    created_at_ms: int
    text: str | None
    start: int
    next: int | None
    total: int | None


class ThreadAncestor(Value):
    """Describe one reply ancestor and any invalidation placeholder."""

    reference: MessageRef | None
    target: str | None
    state: str
    sender_name: str | None = None
    platform_role: str | None = None
    text: str | None = None
    text_truncated: bool = False
    sent_at_ms: int | None = None


class ThreadTrace(Value):
    """Return bounded chronological reply ancestry and its completeness."""

    ancestors: tuple[ThreadAncestor, ...]
    complete: bool


class MemberMatch(Value):
    """Describe one current-group member with its platform-qualified identity."""

    id: str
    name: str | None = None
    card: str | None = None
    platform_role: str | None = None


class MemberLookup(Value):
    """Return bounded member matches and coverage evidence for one query."""

    matched: tuple[MemberMatch, ...]
    complete: bool
    limits: tuple[str, ...] = ()


from apeiria.harness.tools.authoring import (
    AgentRole,
)
