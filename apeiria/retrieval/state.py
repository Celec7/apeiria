"""Retain detached retrieval index progress and prepared page values."""

from dataclasses import dataclass

from apeiria.messaging import Message
from apeiria.text.tokenizer import Token


@dataclass(frozen=True, slots=True)
class IndexState:
    """Capture durable progress before doing tokenizer work outside a transaction."""

    message_cursor: int
    backfill_before: int
    history_complete: bool
    recall_cursor: int
    reconcile_cursor: int


@dataclass(frozen=True, slots=True)
class PreparedDocument:
    """Hold token spans detached from Messaging while a batch is prepared."""

    message: Message
    version: str
    tokens: tuple[Token, ...]
    positions: dict[str, tuple[tuple[int, int], ...]]
    frequencies: dict[str, int]
    truncated: bool


@dataclass(frozen=True, slots=True)
class CommitPage:
    """Group the immutable source and cursor values committed as one index page."""

    channel_id: int
    expected: IndexState | None
    state: IndexState
    prepared: tuple[PreparedDocument, ...]
    removals: set[int]
    recall_cursor: int
    reconcile_cursor: int


class IndexChangedError(RuntimeError):
    """Report that persisted progress changed while a batch was being prepared."""
