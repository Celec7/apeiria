"""Expose detached retrieval results and bounded index progress values."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from apeiria.messaging import MessageRef


class RetrievalValue(BaseModel):
    """Keep public retrieval values immutable and reject undocumented fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class IndexProgress(RetrievalValue):
    """Report one bounded synchronization step without claiming full coverage."""

    indexed: int = Field(ge=0)
    removed: int = Field(ge=0)
    complete: bool
    message_cursor: int = Field(ge=0)


class EmbeddingIndexStatus(RetrievalValue):
    """Report one channel's keyword coverage and optional vector preparation."""

    channel_id: int = Field(ge=1)
    embedding_enabled: bool
    model: str | None = None
    store_ready: bool
    history_complete: bool
    source_count: int = Field(ge=0)
    indexed_count: int | None = Field(default=None, ge=0)
    pending_count: int | None = Field(default=None, ge=0)


class HistoryHit(RetrievalValue):
    """Return a bounded source excerpt whose full text remains in Messaging."""

    reference: MessageRef
    slice_refs: tuple[MessageRef, ...] = ()
    slice_complete: bool = True
    created_at_ms: int = Field(ge=0)
    sender: str
    sender_name: str | None = None
    sender_kind: str
    origin_kind: str
    score: float = Field(ge=0, allow_inf_nan=False)
    excerpt: str = Field(max_length=384)
    omitted_before: bool = False
    omitted_after: bool = False
    index_truncated: bool = False
    exact_match: bool = False


class HistorySearch(RetrievalValue):
    """Return ranked current sources and the finite coverage of their index."""

    hits: tuple[HistoryHit, ...]
    terms: tuple[str, ...]
    complete: bool
    indexed_through: int = Field(ge=0)
    postings_truncated: bool = False
    query_truncated: bool = False
    embedding_used: bool = False
    embedding_degraded: bool = False
    rerank_used: bool = False
    rerank_degraded: bool = False


class SenderFrequency(RetrievalValue):
    """Report one bounded sender's historical message count for a term."""

    sender: str
    messages: int = Field(ge=0)


class TermStatistics(RetrievalValue):
    """Keep group, recent and unambiguous current-sender counts separate."""

    term: str
    group_messages: int = Field(ge=0)
    personal_messages: int | None = Field(default=None, ge=0)
    recent_messages: int = Field(ge=0)
    previous_messages: int = Field(ge=0)
    senders: tuple[SenderFrequency, ...]
    senders_truncated: bool = False


class HistoryStatistics(RetrievalValue):
    """Return channel-scoped term observations before the current input batch."""

    terms: tuple[TermStatistics, ...]
    cooccurrence_messages: int = Field(ge=0)
    complete: bool
    indexed_through: int = Field(ge=0)
    evaluated_before_id: int = Field(ge=0)
    candidate_truncated: bool = False


class AnchorTerm(RetrievalValue):
    """Describe one current term against fixed historical calendar buckets."""

    term: str
    current_messages: int = Field(ge=1)
    bucket_messages: tuple[int, ...]
    bucket_weights: tuple[int, ...]
    history_messages: int = Field(ge=0)
    history_weight: int = Field(ge=0)
    kind: Literal["burst", "periodic", "common"]
    focus_eligible: bool


class HistoryAnchors(RetrievalValue):
    """Return bounded calendar-bucket anchors before the active input batch."""

    terms: tuple[AnchorTerm, ...]
    bucket_days: int = Field(ge=1)
    bucket_count: int = Field(ge=1)
    bucket_human_messages: tuple[int, ...]
    min_bucket_messages: int = Field(ge=1)
    complete: bool
    indexed_through: int = Field(ge=0)
    evaluated_before_id: int = Field(ge=0)
    candidate_truncated: bool = False
