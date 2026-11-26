"""Expose the persisted transcript and warm-card values of the Harness runtime."""

from typing import Literal

from pydantic import Field, model_validator

from apeiria.memory import MemoryCoverage, MemoryDegradation, MemoryItem, MemoryStatus
from apeiria.messaging import MessageRef
from apeiria.models import TranscriptMessage

from .base import Value
from .projections import ConversationContext

CONTEXT_FORMAT = "context.transcript"
CardKind = Literal["focus", "evidence", "landmark"]
FOCUS_TTL_ROUNDS = 2
LANDMARK_TTL_ROUNDS = 1


class WarmCard(Value):
    """Keep one raw-message card with its lifetime and match anchors."""

    kind: CardKind
    anchors: tuple[str, ...] = ()
    refs: tuple[MessageRef, ...] = Field(min_length=1, max_length=10)
    messages: tuple[TranscriptMessage, ...] = Field(min_length=1, max_length=10)
    ttl: int = Field(ge=0)
    initial_ttl: int = Field(ge=1, le=2)

    @model_validator(mode="after")
    def pairing_and_limits(self) -> WarmCard:
        """Keep card refs and projected messages aligned and kind-bounded."""
        if len(self.refs) != len(self.messages):
            message = "卡片引用与消息投影必须一一对应"
            raise ValueError(message)
        if self.kind in {"focus", "evidence"} and self.initial_ttl != FOCUS_TTL_ROUNDS:
            message = "焦点与工具取证卡片初始 TTL 必须为 2"
            raise ValueError(message)
        if self.kind == "landmark" and self.initial_ttl != LANDMARK_TTL_ROUNDS:
            message = "路标卡片初始 TTL 必须为 1"
            raise ValueError(message)
        return self


class ContextSnapshot(ConversationContext):
    """Return context metadata before loading source-sensitive content."""


class ContextTurn(Value):
    """Keep a closed conversation exchange tied to the messages that informed it."""

    messages: tuple[TranscriptMessage, ...]
    sources: tuple[MessageRef, ...]


class PreparedContext(Value):
    """Bind one generation to its context, sources, and reducible inputs."""

    snapshot: ContextSnapshot
    turns: tuple[ContextTurn, ...]
    turn_refs: tuple[str, ...]
    warm_history: tuple[TranscriptMessage, ...] = ()
    warm_history_sources: tuple[MessageRef, ...] = ()
    warm_cards: tuple[WarmCard, ...] = ()
    fresh_messages: tuple[TranscriptMessage, ...]
    fresh_sources: tuple[MessageRef, ...]
    sources: tuple[MessageRef, ...]
    turn_sources: tuple[MessageRef, ...]
    cursor_id: int
    cursor_seq: int
    represented: tuple[MessageRef, ...]
    outbound_ids: tuple[str, ...]
    omitted: bool = False
    history_status: Literal["hit", "no_hit", "degraded"] = "hit"
    strong_anchor: bool = False
    trim_sources: tuple[MessageRef, ...] = ()
    memory_items: tuple[MemoryItem, ...] = ()
    memory_status: MemoryStatus = "no_hit"
    memory_degraded: tuple[MemoryDegradation, ...] = ()
    memory_coverage: MemoryCoverage = Field(default_factory=MemoryCoverage)
    memory_dropped: int = 0
    memory_marker: str = ""


class ContextUpdate(Value):
    """Describe one context turn or an explicit context invalidation."""

    generation: int
    expected_revision: int
    expected_turn_count: int
    mode: Literal["session", "heuristic"]
    turns: tuple[str, ...]
    new_turn: ContextTurn
    cursor_id: int
    cursor_seq: int
    represented: tuple[MessageRef, ...]
    outbound_ids: tuple[str, ...]
    invalidate: bool = False
