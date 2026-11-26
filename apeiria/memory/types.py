"""Define detached memory values, operation receipts and retrieval states."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from apeiria.messaging import MessageRef

type MemorySubjectKind = Literal["person", "group"]
type MemoryAttribution = Literal["direct", "hearsay"]
type MemoryScope = Literal["conversation", "personal"]
type MemoryAudience = Literal["conversation", "groups", "private"]
type MemoryCurrency = Literal["current", "superseded", "retracted"]
type MemoryAccessState = Literal["active", "archived"]
type MemoryLifecycle = Literal["present", "erased"]
type MemoryIntent = Literal["create", "supersede", "retract", "archive"]
type MemoryStatus = Literal[
    "complete", "no_hit", "truncated", "over_budget", "unavailable"
]
type MemoryDegradation = Literal["vector", "membership"]
type MemoryReceiptStatus = Literal[
    "committed",
    "rejected_duplicate",
    "rejected_policy",
    "rejected_erased",
    "rejected_conflict",
    "rejected_invalid",
]
type MemoryTombstoneKind = Literal["memory", "source", "subject"]
type MemoryTombstoneReason = Literal[
    "user_request", "source_deleted", "admin_moderation", "subject_erasure"
]
type MemoryAuditAction = Literal[
    "create", "supersede", "retract", "archive", "erase", "reject", "admin_edit"
]

MEMORY_ID_PATTERN = r"^[0-9a-f]{32}$"
MAX_ASSERTION_CHARS = 4000
MAX_EVIDENCE_CHARS = 512
MAX_MEMORY_EVIDENCE = 8


class Value(BaseModel):
    """Keep memory boundary values immutable and independent from ORM rows."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class MemoryOperationError(ValueError):
    """Reject an invalid memory operation before it can change storage."""


class MemoryPolicyError(MemoryOperationError):
    """Reject a proposal that crosses subject, audience or attribution policy."""


class MemoryInputError(MemoryOperationError):
    """Reject an invalid source, time boundary or operation shape."""


class MemorySubject(Value):
    """Identify a responsible person or group within one platform namespace."""

    platform: str = Field(min_length=1, max_length=64)
    bot: str = Field(min_length=1, max_length=256)
    id: str = Field(min_length=1, max_length=512)
    kind: MemorySubjectKind = "person"

    @property
    def key(self) -> str:
        """Return the storage key shared by subject-scoped queries and locks."""
        return f"{self.platform}:{self.bot}:{self.id}"

    @property
    def display(self) -> str:
        """Return the prefix form used only for model-visible prose."""
        return f"{self.kind}:{self.id}"


class MemoryEvidence(Value):
    """Retain one exact message reference and a short program-derived excerpt."""

    reference: MessageRef
    excerpt: str = Field(min_length=1, max_length=MAX_EVIDENCE_CHARS)


class MemoryItem(Value):
    """Return one memory item with its responsible subject, evidence and status."""

    id: str = Field(pattern=MEMORY_ID_PATTERN)
    subject: MemorySubject
    speaker: MemorySubject | None = None
    attribution: MemoryAttribution
    assertion: str
    scope: MemoryScope
    channel_id: int | None = None
    audience: MemoryAudience
    asserted_at_ms: int
    valid_from_ms: int
    valid_until_ms: int | None = None
    recorded_at_ms: int
    currency: MemoryCurrency
    access: MemoryAccessState
    lifecycle: MemoryLifecycle
    supersedes_id: str | None = Field(default=None, pattern=MEMORY_ID_PATTERN)
    created_at_ms: int
    updated_at_ms: int
    evidence: tuple[MemoryEvidence, ...] = ()
    historical: bool = False


class MemoryConflict(Value):
    """Describe a conflicting current memory without widening its visibility."""

    identity: str = Field(pattern=MEMORY_ID_PATTERN)
    assertion: str | None = None
    asserted_at_ms: int | None = None


class MemoryWriteIntent(Value):
    """Describe one model-authored create, supersede, retract or archive proposal."""

    intent: MemoryIntent
    target_memory_id: str | None = Field(default=None, pattern=MEMORY_ID_PATTERN)
    subject: MemorySubjectKind = "person"
    attribution: MemoryAttribution = "direct"
    assertion: str = Field(default="", max_length=MAX_ASSERTION_CHARS)
    audience: MemoryAudience | None = None
    evidence: tuple[MessageRef, ...] = Field(default=(), max_length=MAX_MEMORY_EVIDENCE)
    valid_until_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def shape_matches_intent(self) -> MemoryWriteIntent:
        """Require exactly the fields each state transition can consume."""
        if self.intent in {"create", "supersede"}:
            if not self.assertion.strip() or self.audience is None or not self.evidence:
                raise ValueError("新增与替代必须提供断言、可见范围与证据")
            if (self.intent == "create") == (self.target_memory_id is not None):
                raise ValueError("新增不得指定目标，替代必须指定目标")
        elif self.intent == "retract":
            if self.target_memory_id is None or not self.evidence:
                raise ValueError("撤回必须指定目标与撤回证据")
            if (
                self.assertion.strip()
                or self.audience is not None
                or self.valid_until_ms is not None
            ):
                raise ValueError("撤回不得携带新的断言、可见范围或时间窗")
        elif self.target_memory_id is None:
            raise ValueError("归档必须指定目标")
        elif (
            self.assertion.strip()
            or self.audience is not None
            or self.evidence
            or self.valid_until_ms is not None
        ):
            raise ValueError("归档不得携带断言、可见范围、证据或时间窗")
        return self


class MemoryWriteReceipt(Value):
    """Report one synchronized write outcome and any visible conflicting item."""

    status: MemoryReceiptStatus
    memory_id: str | None = Field(default=None, pattern=MEMORY_ID_PATTERN)
    reason: str = ""
    conflict: MemoryConflict | None = None
    next: str = ""
    dedupe_skipped: bool = False


class MemoryEraseReceipt(Value):
    """Report one authorized erasure without repeating erased content."""

    status: Literal["erased", "no_hit", "rejected"]
    target_kind: MemoryTombstoneKind
    target_key: str
    reason: str = ""


class MemoryCoverage(Value):
    """Report how much of the visible domain entered scoring and packaging."""

    visible_total: int = Field(default=0, ge=0)
    candidates: int = Field(default=0, ge=0)
    vector_scored: int = Field(default=0, ge=0)
    visible_subjects: int = Field(default=0, ge=0)


class MemoryGroup(Value):
    """Group pack items under the subject responsible for them."""

    subject: MemorySubject
    items: tuple[MemoryItem, ...]


class MemoryPack(Value):
    """Return grouped memory material with independent status and coverage."""

    groups: tuple[MemoryGroup, ...] = ()
    status: MemoryStatus = "no_hit"
    degraded: tuple[MemoryDegradation, ...] = ()
    coverage: MemoryCoverage = MemoryCoverage()
    tokens: int = Field(default=0, ge=0)
    dropped: int = Field(default=0, ge=0)

    @property
    def items(self) -> tuple[MemoryItem, ...]:
        """Flatten groups in presentation order without duplicating storage."""
        return tuple(item for group in self.groups for item in group.items)


class MemoryPage(Value):
    """Return one finite administration page without exposing ORM state."""

    items: tuple[MemoryItem, ...] = ()
    next_after: str | None = None


class MemoryEmbedding(Value):
    """Carry one derived float32 vector with its exact embedding profile."""

    model_id: str = Field(min_length=1, max_length=256)
    dimensions: int = Field(gt=0)
    vector: bytes = Field(min_length=1)
