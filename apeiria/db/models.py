"""Map persisted application records without assigning their business rules."""

from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Collect SQLAlchemy mappings used by canonical Alembic migrations."""


class SudoOperationRow(Base):
    """Retain an admitted sudo operation and its native observation."""

    __tablename__ = "sudo_operations"
    __table_args__ = (
        Index("ix_sudo_operations_effect", "effect", "status"),
        CheckConstraint("status IN ('dispatching', 'returned', 'no_match', 'unknown')"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    effect: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    request: Mapped[dict[str, Any]] = mapped_column(JSON)
    observation: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at_ms: Mapped[int]


class AIPersonaRow(Base):
    """Map reusable persona definitions without owning conversation state."""

    __tablename__ = "ai_personas"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(128), index=True)
    body: Mapped[str] = mapped_column(Text)
    revision: Mapped[int]


class AIPersonaDefaultRow(Base):
    """Map the global default selection separately from explicit session bindings."""

    __tablename__ = "ai_persona_default"
    __table_args__ = (CheckConstraint("id = 1"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    persona_id: Mapped[str] = mapped_column(ForeignKey("ai_personas.id"))
    revision: Mapped[int]


class AIContextRow(Base):
    """Map the latest event-derived conversation context projection."""

    __tablename__ = "ai_contexts"

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), default="session")
    generation: Mapped[int]
    revision: Mapped[int]
    cursor_id: Mapped[int]
    cursor_seq: Mapped[int]
    persona_id: Mapped[str | None] = mapped_column(
        ForeignKey("ai_personas.id", name="fk_ai_contexts_persona_id"), nullable=True
    )
    discard_before_seq: Mapped[int] = mapped_column(default=0)
    turn_count: Mapped[int]
    represented: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    outbound_ids: Mapped[list[str]] = mapped_column(JSON, default=list)


class AIContextTurnRow(Base):
    """Map the active ordered transcript to shared immutable turn materials."""

    __tablename__ = "ai_context_turns"

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    generation: Mapped[int] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    content_id: Mapped[str] = mapped_column(ForeignKey("ai_content.id"))
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class AIEventRow(Base):
    """Map ordered Harness facts independently from ordinary chat history."""

    __tablename__ = "ai_events"
    __table_args__ = (
        UniqueConstraint("channel_id", "seq"),
        UniqueConstraint("channel_id", "key"),
        CheckConstraint("seq >= 1"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    seq: Mapped[int]
    key: Mapped[str] = mapped_column(String(256))
    version: Mapped[int]
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at_ms: Mapped[int]
    run_id: Mapped[str | None] = mapped_column(String(32), index=True)


class AIEventCheckpointRow(Base):
    """Map the validated prefix state that replaces expired channel event rows."""

    __tablename__ = "ai_event_checkpoints"

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    through_seq: Mapped[int]
    through_event_id: Mapped[int]
    version: Mapped[int]
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at_ms: Mapped[int]


class AIContentRow(Base):
    """Map immutable shared material separately from retained event metadata."""

    __tablename__ = "ai_content"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    format: Mapped[str] = mapped_column(String(32))
    version: Mapped[int]
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at_ms: Mapped[int]


class AIContentUseRow(Base):
    """Track independent run/context ownership so shared content is not freed early."""

    __tablename__ = "ai_content_uses"

    content_id: Mapped[str] = mapped_column(
        ForeignKey("ai_content.id"), primary_key=True
    )
    owner_kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    expires_at_ms: Mapped[int | None] = mapped_column(index=True)


class AIRunRow(Base):
    """Map the current run query state owned by Harness event transitions."""

    __tablename__ = "ai_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    context: Mapped[dict[str, Any]] = mapped_column(JSON)
    inputs: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    interactions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    tasks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    started_at_ms: Mapped[int]
    ended_at_ms: Mapped[int | None]
    retention_at_ms: Mapped[int | None] = mapped_column(index=True)


class AIRunObservationRow(Base):
    """Map the time-bounded, content-free observation for one terminal run."""

    __tablename__ = "ai_run_observations"

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), index=True)
    retention_at_ms: Mapped[int] = mapped_column(index=True)
    expires_at_ms: Mapped[int] = mapped_column(index=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)


class AIObservationDailyRow(Base):
    """Map identity-free daily counters grouped by stable observation dimensions."""

    __tablename__ = "ai_observation_daily"
    __table_args__ = (
        UniqueConstraint("day", "mode", "trigger", "dimension", "value", "result"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    mode: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(16))
    dimension: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(256))
    result: Mapped[str] = mapped_column(String(32))
    count: Mapped[int]
    duration_ms: Mapped[int]


class AIInputRow(Base):
    """Map pending and claimed input indexes derived alongside durable facts."""

    __tablename__ = "ai_inputs"
    __table_args__ = (Index("ix_ai_inputs_pending", "channel_id", "status", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), unique=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    seq: Mapped[int]
    status: Mapped[str] = mapped_column(String(32))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("ai_runs.id"))
    accepted_seq: Mapped[int]
    cue: Mapped[str] = mapped_column(String(16), default="direct")
    ready: Mapped[bool] = mapped_column(default=True)
    assessment_id: Mapped[str | None] = mapped_column(String(32))
    prefix: Mapped[str | None] = mapped_column(Text)


class AIInteractionInputRow(Base):
    """Map admitted interaction triggers separately from message inputs."""

    __tablename__ = "ai_interaction_inputs"
    __table_args__ = (
        Index(
            "ix_ai_interaction_inputs_pending",
            "channel_id",
            "status",
            "interaction_id",
        ),
    )

    interaction_id: Mapped[int] = mapped_column(
        ForeignKey("message_interactions.id"), primary_key=True
    )
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    status: Mapped[str] = mapped_column(String(32))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("ai_runs.id"))
    accepted_seq: Mapped[int]
    assessment_id: Mapped[str | None] = mapped_column(String(32))
    ready: Mapped[bool] = mapped_column(default=False)


class AIAdmissionRow(Base):
    """Map durable admission cutoffs derived from conversation stop facts."""

    __tablename__ = "ai_admission"
    __table_args__ = (CheckConstraint("stopped_before_seq >= 0"),)

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    stopped_before_seq: Mapped[int] = mapped_column(default=0)


class RetrievalIndexStateRow(Base):
    """Map bounded history, recall and source-reconciliation cursors per channel."""

    __tablename__ = "retrieval_index_state"
    __table_args__ = (
        CheckConstraint("message_cursor >= 0"),
        CheckConstraint("backfill_before >= 0"),
        CheckConstraint("recall_cursor >= 0"),
        CheckConstraint("reconcile_cursor >= 0"),
    )

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    message_cursor: Mapped[int] = mapped_column(default=0)
    backfill_before: Mapped[int] = mapped_column(default=0)
    history_complete: Mapped[bool] = mapped_column(default=False)
    recall_cursor: Mapped[int] = mapped_column(default=0)
    reconcile_cursor: Mapped[int] = mapped_column(default=0)
    updated_at_ms: Mapped[int]


class RetrievalDocumentRow(Base):
    """Map token metadata for one source without copying its original message body."""

    __tablename__ = "retrieval_index_documents"
    __table_args__ = (
        CheckConstraint("token_count >= 0"),
        Index("ix_retrieval_documents_channel_id", "channel_id", "message_id"),
    )

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    seq: Mapped[int]
    created_at_ms: Mapped[int]
    sender: Mapped[str] = mapped_column(String(512))
    sender_kind: Mapped[str] = mapped_column(String(16))
    origin_kind: Mapped[str] = mapped_column(String(16))
    source_version: Mapped[str] = mapped_column(String(64))
    token_count: Mapped[int]
    truncated: Mapped[bool] = mapped_column(default=False)


class RetrievalTermRow(Base):
    """Map bounded token frequencies and original code-point positions by source."""

    __tablename__ = "retrieval_index_terms"
    __table_args__ = (
        CheckConstraint("frequency >= 1"),
        Index("ix_retrieval_terms_channel_term", "channel_id", "term", "message_id"),
    )

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    term: Mapped[str] = mapped_column(String(256), primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("retrieval_index_documents.message_id"), primary_key=True
    )
    frequency: Mapped[int]
    positions: Mapped[list[list[int]]] = mapped_column(JSON)


class MemoryItemRow(Base):
    """Map one subject assertion with its evidence-derived scope and lifecycle."""

    __tablename__ = "memory_items"
    __table_args__ = (
        CheckConstraint("subject_kind IN ('person', 'group')"),
        CheckConstraint("attribution IN ('direct', 'hearsay')"),
        CheckConstraint("scope IN ('conversation', 'personal')"),
        CheckConstraint("audience IN ('conversation', 'groups', 'private')"),
        CheckConstraint("currency IN ('current', 'superseded', 'retracted')"),
        CheckConstraint("access IN ('active', 'archived')"),
        CheckConstraint("lifecycle IN ('present', 'erased')"),
        CheckConstraint("token_count >= 0"),
        CheckConstraint(
            "(scope = 'conversation' AND channel_id IS NOT NULL "
            "AND audience = 'conversation') OR "
            "(scope = 'personal' AND channel_id IS NULL "
            "AND audience IN ('groups', 'private'))",
            name="ck_memory_scope_audience",
        ),
        CheckConstraint(
            "audience <> 'groups' OR attribution = 'direct'",
            name="ck_memory_groups_direct",
        ),
        CheckConstraint(
            "(subject_kind = 'group' AND scope = 'conversation' "
            "AND audience = 'conversation' AND speaker_platform IS NULL "
            "AND speaker_bot IS NULL AND speaker_id IS NULL) OR "
            "(subject_kind = 'person' AND speaker_platform = subject_platform "
            "AND speaker_bot = subject_bot AND speaker_id = subject_id)",
            name="ck_memory_subject_speaker",
        ),
        CheckConstraint(
            "valid_until_ms IS NULL OR valid_until_ms >= valid_from_ms",
            name="ck_memory_valid_window",
        ),
        CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name="ck_memory_supersedes_self",
        ),
        Index("ix_memory_items_state", "lifecycle", "access", "currency"),
        Index("ix_memory_items_channel", "channel_id", "currency", "lifecycle"),
        Index(
            "ix_memory_items_subject",
            "subject_platform",
            "subject_bot",
            "subject_id",
            "currency",
        ),
        Index(
            "ix_memory_items_expiry",
            "valid_until_ms",
            sqlite_where=text("currency = 'current' AND valid_until_ms IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    subject_platform: Mapped[str] = mapped_column(String(64))
    subject_bot: Mapped[str] = mapped_column(String(256))
    subject_id: Mapped[str] = mapped_column(String(512))
    subject_kind: Mapped[str] = mapped_column(String(16))
    speaker_platform: Mapped[str | None] = mapped_column(String(64), nullable=True)
    speaker_bot: Mapped[str | None] = mapped_column(String(256), nullable=True)
    speaker_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    attribution: Mapped[str] = mapped_column(String(16))
    assertion: Mapped[str] = mapped_column(Text)
    lexical_terms: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int]
    lexical_version: Mapped[int]
    scope: Mapped[str] = mapped_column(String(16))
    channel_id: Mapped[int | None] = mapped_column(ForeignKey("channels.id"))
    audience: Mapped[str] = mapped_column(String(16))
    asserted_at_ms: Mapped[int]
    valid_from_ms: Mapped[int]
    valid_until_ms: Mapped[int | None]
    recorded_at_ms: Mapped[int]
    currency: Mapped[str] = mapped_column(String(16), default="current")
    access: Mapped[str] = mapped_column(String(16), default="active")
    lifecycle: Mapped[str] = mapped_column(String(16), default="present")
    supersedes_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at_ms: Mapped[int]
    updated_at_ms: Mapped[int]


class MemoryEvidenceRow(Base):
    """Map one ordered message citation without copying message bodies."""

    __tablename__ = "memory_evidence"
    __table_args__ = (
        CheckConstraint("ordinal >= 0"),
        CheckConstraint("seq >= 1"),
        Index("ix_memory_evidence_message", "message_id"),
    )

    memory_id: Mapped[str] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int]
    message_id: Mapped[int]
    seq: Mapped[int]
    excerpt: Mapped[str] = mapped_column(String(512))


class MemoryTombstoneRow(Base):
    """Map permanent exclusion locks for items, sources and subjects."""

    __tablename__ = "memory_tombstones"
    __table_args__ = (
        CheckConstraint("target_kind IN ('memory', 'source', 'subject')"),
        CheckConstraint(
            "reason IN ('user_request', 'source_deleted', "
            "'admin_moderation', 'subject_erasure')"
        ),
    )

    target_kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    target_key: Mapped[str] = mapped_column(String(1024), primary_key=True)
    actor: Mapped[str] = mapped_column(String(256))
    reason: Mapped[str] = mapped_column(String(32))
    created_at_ms: Mapped[int]


class MemoryMaintenanceStateRow(Base):
    """Map source-invalidation cursors per conversation without skipping gaps."""

    __tablename__ = "memory_maintenance_state"
    __table_args__ = (
        CheckConstraint("recall_cursor >= 0"),
        CheckConstraint("evidence_cursor >= 0"),
    )

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    recall_cursor: Mapped[int] = mapped_column(default=0)
    evidence_cursor: Mapped[int] = mapped_column(default=0)
    updated_at_ms: Mapped[int]


class MemoryAuditRow(Base):
    """Map memory operations without retaining assertion or evidence bodies."""

    __tablename__ = "memory_audit"
    __table_args__ = (
        CheckConstraint(
            "action IN ('create', 'supersede', 'retract', 'archive', "
            "'erase', 'reject', 'admin_edit')"
        ),
        Index("ix_memory_audit_created", "created_at_ms", "id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    memory_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(256))
    idempotency_key: Mapped[str | None] = mapped_column(
        String(160), unique=True, nullable=True
    )
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int]


class MemoryIndexStateRow(Base):
    """Map the derived lexical and embedding index versions."""

    __tablename__ = "memory_index_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class MemoryVectorRow(Base):
    """Map one derived float32 embedding for a currently present item."""

    __tablename__ = "memory_vectors"
    __table_args__ = (CheckConstraint("dims > 0"),)

    memory_id: Mapped[str] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), primary_key=True
    )
    model_id: Mapped[str] = mapped_column(String(256))
    dims: Mapped[int]
    vector: Mapped[bytes] = mapped_column(LargeBinary)


class ModelCallRow(Base):
    """Map logical model calls without storing generation content or secrets."""

    __tablename__ = "model_calls"
    __table_args__ = (
        Index("ix_model_calls_started_id", "started_at_ms", "id"),
        Index("ix_model_calls_ended_id", "ended_at_ms", "id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    supplier: Mapped[str] = mapped_column(String(128))
    model: Mapped[str] = mapped_column(String(256))
    upstream_model: Mapped[str] = mapped_column(String(256))
    caller: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(64))
    config_hash: Mapped[str] = mapped_column(String(64))
    started_at_ms: Mapped[int]
    ended_at_ms: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(32), index=True)
    error_code: Mapped[str | None] = mapped_column(String(64))
    usage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ModelAttemptRow(Base):
    """Map each actual supplier request separately from its logical call."""

    __tablename__ = "model_attempts"
    __table_args__ = (UniqueConstraint("call_id", "number"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("model_calls.id"), index=True)
    number: Mapped[int]
    started_at_ms: Mapped[int]
    ended_at_ms: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(32))
    error_code: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(256))
    usage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    estimated_cost: Mapped[str | None] = mapped_column(String(64))
    cost_currency: Mapped[str | None] = mapped_column(String(3))
    cost_status: Mapped[str] = mapped_column(String(16), default="unknown")
    price_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ModelDailyRow(Base):
    """Map settled call/attempt totals independently from expiring detail rows."""

    __tablename__ = "model_daily"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    supplier: Mapped[str] = mapped_column(String(128), primary_key=True)
    model: Mapped[str] = mapped_column(String(256), primary_key=True)
    caller: Mapped[str] = mapped_column(String(128), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), primary_key=True)
    level: Mapped[str] = mapped_column(String(16), primary_key=True)
    count: Mapped[int]
    usage: Mapped[dict[str, Any]] = mapped_column(JSON)
    cost: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    elapsed_ms: Mapped[int]
    minimum_ms: Mapped[int]
    maximum_ms: Mapped[int]


class SessionRow(Base):
    """Map administrator sessions owned by web authentication."""

    __tablename__ = "admin_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    credential_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[int]


class ChannelRow(Base):
    """Map stable conversation identities owned by Messaging."""

    __tablename__ = "channels"
    __table_args__ = (
        UniqueConstraint("platform", "bot", "kind", "parent", "target"),
        CheckConstraint("kind IN ('private', 'group', 'guild', 'channel')"),
        CheckConstraint("next_seq >= 1"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(64))
    bot: Mapped[str] = mapped_column(String(256))
    kind: Mapped[str] = mapped_column(String(16))
    target: Mapped[str] = mapped_column(String(512))
    parent: Mapped[str] = mapped_column(String(512), default="", server_default="")
    next_seq: Mapped[int] = mapped_column(default=1)


class ChannelProfileRow(Base):
    """Map mutable presentation metadata to a stable conversation identity."""

    __tablename__ = "channel_profiles"

    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(512))
    avatar_url: Mapped[str | None] = mapped_column(String(2048))
    source: Mapped[str] = mapped_column(String(64))
    fetched_at_ms: Mapped[int]


class IdentityProfileRow(Base):
    """Map current presentation metadata to one platform user."""

    __tablename__ = "identity_profiles"

    platform: Mapped[str] = mapped_column(String(64), primary_key=True)
    bot: Mapped[str] = mapped_column(String(256), primary_key=True)
    user: Mapped[str] = mapped_column("user_id", String(512), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(512))
    avatar_url: Mapped[str | None] = mapped_column(String(2048))
    source: Mapped[str] = mapped_column(String(64))
    fetched_at_ms: Mapped[int]


class MessageRow(Base):
    """Map ordered, deduplicated message facts owned by Messaging."""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("channel_id", "seq"),
        UniqueConstraint("channel_id", "direction", "external_id"),
        CheckConstraint("seq >= 1"),
        CheckConstraint("direction IN ('in', 'out')"),
        Index("ix_messages_channel_id_id", "channel_id", "id"),
        Index("ix_messages_channel_reply_to", "channel_id", "reply_to"),
        Index("ix_messages_cleanup", "cleared", "created_at_ms", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    seq: Mapped[int]
    direction: Mapped[str] = mapped_column(String(3))
    sender: Mapped[str] = mapped_column(String(512))
    text: Mapped[str] = mapped_column(Text)
    segments: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    external_id: Mapped[str | None] = mapped_column(String(512))
    created_at_ms: Mapped[int]
    cleared: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    recalled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    sender_kind: Mapped[str] = mapped_column(String(16), default="unknown")
    sender_bot_confirmed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    sender_name: Mapped[str | None] = mapped_column(String(512))
    sender_nickname: Mapped[str | None] = mapped_column(String(512))
    sender_avatar: Mapped[str | None] = mapped_column(String(2048))
    platform_role: Mapped[str | None] = mapped_column(String(512))
    sender_title: Mapped[str | None] = mapped_column(String(512))
    recipient: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    origin: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    caused_by: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    sent_at_ms: Mapped[int | None]
    reply_to: Mapped[str | None] = mapped_column(String(512))


class MessageObservationRow(Base):
    """Map separate raw event and API observations to one durable message."""

    __tablename__ = "message_observations"
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)


class MessageRecallRow(Base):
    """Map source-specific deletion evidence without consuming message sequences."""

    __tablename__ = "message_recalls"
    __table_args__ = (
        UniqueConstraint("channel_id", "external_id", "kind"),
        CheckConstraint("kind IN ('event', 'api')"),
        Index("ix_message_recalls_channel_id_id", "channel_id", "id"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    external_id: Mapped[str] = mapped_column(String(512))
    kind: Mapped[str] = mapped_column(String(16))
    operator: Mapped[str | None] = mapped_column(String(512))
    occurred_at_ms: Mapped[int | None]
    created_at_ms: Mapped[int]
    observation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class MessageInteractionRow(Base):
    """Map platform interactions separately from ordered chat messages."""

    __tablename__ = "message_interactions"
    __table_args__ = (
        CheckConstraint("kind IN ('reaction', 'poke')"),
        CheckConstraint("source IN ('action', 'event')"),
        CheckConstraint("operation IS NULL OR operation IN ('add', 'remove')"),
        UniqueConstraint("channel_id", "source", "source_identity"),
        Index("ix_message_interactions_channel_id_id", "channel_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    kind: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(512))
    target_user: Mapped[str | None] = mapped_column(String(512), nullable=True)
    target_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id"), nullable=True
    )
    target_external_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    reaction: Mapped[str | None] = mapped_column(String(128), nullable=True)
    operation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source: Mapped[str] = mapped_column(String(16))
    source_identity: Mapped[str | None] = mapped_column(String(512), nullable=True)
    occurred_at_ms: Mapped[int | None]
    created_at_ms: Mapped[int]


class WebChatConversationRow(Base):
    """Map conversation metadata without independent users, groups or members."""

    __tablename__ = "webchat_conversations"
    __table_args__ = (CheckConstraint("kind IN ('private', 'group')"),)
    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16))
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), unique=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class WebChatDispatchRow(Base):
    """Map native dispatch outcomes for already persisted WebChat input."""

    __tablename__ = "webchat_dispatches"
    __table_args__ = (
        CheckConstraint("status IN ('dispatching', 'processed', 'unknown')"),
    )

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))


class AttachmentBlobRow(Base):
    """Map one immutable content blob shared by named attachment references."""

    __tablename__ = "attachment_blobs"
    __table_args__ = (Index("ix_attachment_blobs_retired", "retired_at_ms"),)

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    path: Mapped[str] = mapped_column(String(512), unique=True)
    size: Mapped[int]
    media_type: Mapped[str] = mapped_column(String(128))
    created_at_ms: Mapped[int]
    retired_at_ms: Mapped[int | None]


class AttachmentRow(Base):
    """Map one named attachment reference to shared immutable content."""

    __tablename__ = "attachments"
    __table_args__ = (
        CheckConstraint("source IN ('upload', 'cache')"),
        Index("ix_attachments_sha256", "sha256"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sha256: Mapped[str] = mapped_column(
        ForeignKey("attachment_blobs.sha256", ondelete="RESTRICT")
    )
    name: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(16))
    created_at_ms: Mapped[int]
    last_accessed_at_ms: Mapped[int | None]


class AttachmentOwnerRow(Base):
    """Map one time-bounded upload or cache ownership edge."""

    __tablename__ = "attachment_owners"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'lease' AND owner_id = '' AND path = '') "
            "OR (kind = 'cache' AND owner_id <> '')"
        ),
        Index("ix_attachment_owners_expiry", "expires_at_ms"),
        Index("ix_attachment_owners_owner", "kind", "owner_id"),
    )

    ref_id: Mapped[str] = mapped_column(
        ForeignKey("attachments.id", ondelete="RESTRICT"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(8), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    path: Mapped[str] = mapped_column(String(128), primary_key=True)
    expires_at_ms: Mapped[int]


class MessageAttachmentRow(Base):
    """Index one live message reference to an attachment identity."""

    __tablename__ = "message_attachments"
    __table_args__ = (Index("ix_message_attachments_ref", "ref_id"),)

    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    ref_id: Mapped[str] = mapped_column(
        ForeignKey("attachments.id", ondelete="RESTRICT"), primary_key=True
    )


class AttachmentCollectorRow(Base):
    """Retain the durable blob sweep cursor for the attachment collector."""

    __tablename__ = "attachment_collector"
    __table_args__ = (CheckConstraint("id = 1"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    blob_cursor: Mapped[str] = mapped_column(
        String(64), default="", server_default=text("''")
    )


class AccessRow(Base):
    """Map one atomic plugin response policy and its concurrent-edit revision."""

    __tablename__ = "plugin_access"
    __table_args__ = (CheckConstraint("id = 1"), CheckConstraint("revision >= 1"))
    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int]
    value: Mapped[dict[str, Any]] = mapped_column(JSON)


class ReminderTaskRow(Base):
    """Map fixed reminder definitions owned by the native reminder capability."""

    __tablename__ = "reminder_tasks"
    __table_args__ = (
        CheckConstraint("version >= 1"),
        Index("ix_reminder_tasks_due", "state", "due_at_ms"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), index=True)
    creator: Mapped[str] = mapped_column(String(512))
    source_message_id: Mapped[int]
    due_at_ms: Mapped[int]
    max_delay_ms: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    created_at_ms: Mapped[int]


class ReminderOccurrenceRow(Base):
    """Map one durable scheduled effect and its known settlement state."""

    __tablename__ = "reminder_occurrences"
    __table_args__ = (
        UniqueConstraint("task_id", "version", "due_at_ms"),
        Index("ix_reminder_occurrences_due", "state", "due_at_ms"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("reminder_tasks.id"))
    version: Mapped[int]
    due_at_ms: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    started_at_ms: Mapped[int | None]
    finished_at_ms: Mapped[int | None]
    result_code: Mapped[str | None] = mapped_column(String(64))
    message_refs: Mapped[list[dict[str, int]]] = mapped_column(JSON, default=list)


class ScheduledTaskRow(Base):
    """Map one creator-scoped scheduled Agent instruction."""

    __tablename__ = "scheduled_agent_tasks"
    __table_args__ = (
        CheckConstraint("version >= 1"),
        Index("ix_scheduled_agent_tasks_channel_state", "channel_id", "state"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), index=True)
    creator: Mapped[str] = mapped_column(String(512))
    source_message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    source_seq: Mapped[int]
    due_at_ms: Mapped[int]
    max_delay_ms: Mapped[int]
    instruction: Mapped[str] = mapped_column(Text)
    created_at_ms: Mapped[int]


class ScheduledTaskOccurrenceRow(Base):
    """Map one durable task trigger reservation and its Run settlement."""

    __tablename__ = "scheduled_agent_task_occurrences"
    __table_args__ = (
        UniqueConstraint("task_id", "version", "due_at_ms"),
        Index("ix_scheduled_agent_task_occurrences_due", "state", "due_at_ms"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("scheduled_agent_tasks.id"), index=True
    )
    version: Mapped[int]
    due_at_ms: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[str | None] = mapped_column(String(32), index=True)
    started_at_ms: Mapped[int | None]
    finished_at_ms: Mapped[int | None]
    result_code: Mapped[str | None] = mapped_column(String(64))
