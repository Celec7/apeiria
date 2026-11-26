"""Record ordered execution facts independently from live database rows."""

from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from apeiria.messaging import InteractionRef, MessageRef
from apeiria.models import ModelRef

from .attention import AttentionOverride, AttentionPolicy
from .base import Value
from .personas import PersonaBinding, RunContext, ScheduledTask

Outcome = Literal["finished", "silent", "failed", "cancelled", "interrupted"]
InputCue = Literal["direct", "addressed", "ambient"]
AssessmentOutcome = Literal[
    "proceed", "filtered", "paced", "declined", "failed", "superseded", "interrupted"
]
JUDGMENT_FAIL_OPEN_CODES = frozenset(
    {
        "authentication",
        "connection",
        "deadline",
        "disabled",
        "incomplete_stream",
        "invalid_output",
        "invalid_response",
        "invalid_stream",
        "quota",
        "rate_limit",
        "supplier_error",
        "timeout",
        "unavailable",
        "unsupported_model",
    }
)
"""Retain only judgment failures that may safely fall through to the main Run."""


class AttentionConfigured(Value):
    """Record an administrator's channel choices without restarting active work."""

    kind: Literal["attention.configured"] = "attention.configured"
    revision: int = Field(ge=1)
    overrides: AttentionOverride


class InputAccepted(Value):
    """Record a committed message admitted as a future trigger exactly once."""

    kind: Literal["input.accepted"] = "input.accepted"
    reference: MessageRef
    cue: InputCue = "direct"
    ready: bool = True
    prefix: str | None = Field(default=None, min_length=1, max_length=65536)

    @model_validator(mode="after")
    def explicit_prefix(self) -> InputAccepted:
        """Keep recognized trigger decoration exclusive to explicit input admission."""
        if self.prefix is not None and self.cue != "direct":
            raise ValueError("前缀接纳必须是明确请求")
        return self


class InteractionAccepted(Value):
    """Record a persisted interaction admitted as a separate Harness trigger."""

    kind: Literal["interaction.accepted"] = "interaction.accepted"
    reference: InteractionRef


def _same_channel_batch(
    inputs: tuple[MessageRef, ...],
    interactions: tuple[InteractionRef, ...],
    message: str,
) -> None:
    """Require one non-empty batch of unique references from a single channel."""
    references = (*inputs, *interactions)
    if (
        not references
        or len({(type(item), item.id) for item in references}) != len(references)
        or len({item.channel_id for item in references}) != 1
    ):
        raise ValueError(message)


class InputsAssessed(Value):
    """Settle one fixed participation batch without asserting a public response."""

    kind: Literal["inputs.assessed"] = "inputs.assessed"
    assessment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    inputs: tuple[MessageRef, ...] = Field(default=(), max_length=200)
    interactions: tuple[InteractionRef, ...] = Field(default=(), max_length=200)
    generation: int = Field(ge=0)
    outcome: AssessmentOutcome
    code: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def trigger_sources(self) -> InputsAssessed:
        """Require one fixed, non-empty trigger batch in a single conversation."""
        _same_channel_batch(
            self.inputs, self.interactions, "参与判断需要同一会话中的唯一持久触发"
        )
        return self


class InputsInvalidated(Value):
    """Withdraw an unused approval without rewriting its original judgment."""

    kind: Literal["inputs.invalidated"] = "inputs.invalidated"
    assessment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    inputs: tuple[MessageRef, ...] = Field(default=(), max_length=200)
    interactions: tuple[InteractionRef, ...] = Field(default=(), max_length=200)
    code: Literal["persona_changed"] = "persona_changed"

    @model_validator(mode="after")
    def trigger_sources(self) -> InputsInvalidated:
        """Require one non-empty set of references from the same channel."""
        _same_channel_batch(
            self.inputs, self.interactions, "失效处分需要同一会话中的唯一触发"
        )
        return self


class InputsStopped(Value):
    """Record a message boundary before which pending triggers are settled."""

    kind: Literal["inputs.stopped"] = "inputs.stopped"
    boundary: MessageRef


class AttentionStarted(Value):
    """Reserve a fixed attention opportunity and its once-only pacing charge."""

    kind: Literal["attention.started"] = "attention.started"
    assessment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    inputs: tuple[MessageRef, ...] = Field(default=(), max_length=200)
    interactions: tuple[InteractionRef, ...] = Field(default=(), max_length=200)
    generation: int = Field(ge=0)
    capacity: int = Field(ge=1, le=10)
    balance: float = Field(ge=0, le=10, allow_inf_nan=False)
    refilled_at_ms: int = Field(ge=0)
    refill_interval_ms: int = Field(ge=1)
    charged: bool
    policy: AttentionPolicy
    defaults: AttentionPolicy
    policy_revision: int = Field(default=0, ge=0)
    persona: PersonaBinding | None = None

    @model_validator(mode="after")
    def trigger_sources(self) -> AttentionStarted:
        """Bind attention to one non-empty batch of message or interaction facts."""
        _same_channel_batch(
            self.inputs, self.interactions, "关注机会需要同一会话中的唯一持久触发"
        )
        return self


class JudgmentRequested(Value):
    """Bind one isolated model request to a reserved attention opportunity."""

    kind: Literal["judgment.requested"] = "judgment.requested"
    assessment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    model: ModelRef
    request_ref: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt_version: str = Field(min_length=1, max_length=64)


class JudgmentObserved(Value):
    """Record actual model interpretation separately from formal-run admission."""

    kind: Literal["judgment.observed"] = "judgment.observed"
    assessment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    report_ref: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["complete", "failed", "interrupted"]
    disposition: AssessmentOutcome
    decision: bool | None = None
    call_id: str | None = Field(default=None, min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=64)


class WatchdogRequested(Value):
    """Record one bounded, tool-free progress evaluation request."""

    kind: Literal["watchdog.requested"] = "watchdog.requested"
    run_id: str
    assessment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    step_id: str
    generation: int = Field(ge=0)
    model: ModelRef
    request_ref: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt_version: str = Field(min_length=1, max_length=64)


class WatchdogObserved(Value):
    """Persist a supervision result separately from its safe-point effect."""

    kind: Literal["watchdog.observed"] = "watchdog.observed"
    run_id: str
    assessment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    generation: int = Field(ge=0)
    status: Literal["complete", "failed"]
    disposition: Literal["continue", "correct", "stop", "none"]
    report_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    code: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def report_matches_status(self) -> WatchdogObserved:
        """Require stored model evidence only for a valid complete assessment."""
        if self.status == "complete" and self.report_ref is None:
            raise ValueError("监督结果状态与报告材料不一致")
        if (self.status == "complete" and self.disposition == "none") or (
            self.status == "failed" and self.disposition != "none"
        ):
            raise ValueError("监督结果处分与技术状态不一致")
        return self


class RunStarted(Value):
    """Record an atomic claim of actual input references for one channel."""

    kind: Literal["run.started"] = "run.started"
    run_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    context: RunContext
    inputs: tuple[MessageRef, ...] = ()
    interactions: tuple[InteractionRef, ...] = ()
    tasks: tuple[ScheduledTask, ...] = ()

    @model_validator(mode="after")
    def has_trigger(self) -> RunStarted:
        """Require a committed message or scheduled task to start a Run."""
        references = (*self.inputs, *self.interactions)
        if not references and not self.tasks:
            raise ValueError
        if len({item.channel_id for item in references}) > 1:
            reason = "AI 执行触发必须属于同一会话"
            raise ValueError(reason)
        return self


class RunSteered(Value):
    """Attach newly accepted message references at a safe execution boundary."""

    kind: Literal["run.steered"] = "run.steered"
    run_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    inputs: tuple[MessageRef, ...] = ()
    tasks: tuple[ScheduledTask, ...] = ()

    @model_validator(mode="after")
    def has_trigger(self) -> RunSteered:
        """Require a new message or scheduled task at a safe point."""
        if not self.inputs and not self.tasks:
            raise ValueError
        if len({item.channel_id for item in self.inputs}) > 1:
            reason = "AI 执行 steer 触发必须属于同一会话"
            raise ValueError(reason)
        return self


class RunEnded(Value):
    """Record processing termination without asserting that delivery succeeded."""

    kind: Literal["run.ended"] = "run.ended"
    run_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    outcome: Outcome
    retention_at_ms: int | None = Field(default=None, ge=0)
    error_code: str | None = Field(default=None, max_length=64)
    error_message: str | None = Field(default=None, max_length=512)


class ContextCommitted(Value):
    """Publish one active context revision with its independently held turns."""

    kind: Literal["context.committed"] = "context.committed"
    run_id: str
    mode: Literal["session", "heuristic"]
    generation: int = Field(ge=0)
    revision: int = Field(ge=1)
    keep_count: int = Field(ge=0)
    ordinal: int = Field(ge=1)
    turn_ref: str = Field(pattern=r"^[0-9a-f]{64}$")
    turn_sources: tuple[MessageRef, ...]
    cursor_id: int = Field(ge=0)
    cursor_seq: int = Field(ge=0)
    represented: tuple[MessageRef, ...]
    outbound_ids: tuple[str, ...]


class ContextCompacted(Value):
    """Replace settled context outside a Run after a serialized control request."""

    kind: Literal["context.compacted"] = "context.compacted"
    mode: Literal["session"] = "session"
    generation: int = Field(ge=0)
    revision: int = Field(ge=1)
    previous_turns: tuple[str, ...]
    keep_count: int = Field(ge=0)
    turn_ref: str = Field(pattern=r"^[0-9a-f]{64}$")
    turn_sources: tuple[MessageRef, ...]
    boundary: MessageRef
    cursor_id: int = Field(ge=0)
    cursor_seq: int = Field(ge=0)
    call_id: str | None = Field(default=None, max_length=128)
    prompt_version: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def paired_summary_metadata(self) -> ContextCompacted:
        """Keep summary invocation identity complete when a model call occurred."""
        values = (self.call_id, self.prompt_version)
        if any(value is not None for value in values) and any(
            value is None for value in values
        ):
            raise ValueError("上下文摘要调用元数据必须完整")
        if self.boundary not in self.turn_sources:
            raise ValueError("压缩边界必须在上下文来源中")
        return self


class ContextChanged(Value):
    """Record a controlled context boundary without changing chat history."""

    kind: Literal["context.changed"] = "context.changed"
    reason: Literal["reset", "persona", "mode"]
    mode: Literal["session", "heuristic"]
    generation: int = Field(ge=1)
    revision: int = Field(ge=1)
    boundary: MessageRef
    cursor_id: int = Field(ge=0)
    cursor_seq: int = Field(ge=0)
    persona_id: str | None = Field(default=None, min_length=1, max_length=128)
    discard_before_seq: int = Field(default=0, ge=0)


class ToolInfo(Value):
    """Capture schema identity separately from the specific registered function."""

    owner: str
    name: str
    wire_name: str
    version: str
    registration_id: str
    effects: Literal["read", "action"]
    background: bool = False
    repeatable: bool = False
    control: Literal["finish"] | None = None
    exclusive: bool = False
    output: dict[str, JsonValue] | None = None


class CallInfo(Value):
    """Retain a model's requested tool identity without its argument body."""

    id: str
    name: str


class StepStarted(Value):
    """Record exact model material and declaration versions before generation."""

    kind: Literal["step.started"] = "step.started"
    run_id: str
    step_id: str
    request_ref: str
    prompt_version: str | None = None
    tools: tuple[ToolInfo, ...]
    sources: tuple[MessageRef, ...]
    interaction_sources: tuple[InteractionRef, ...] = ()
    tool_tasks: tuple[str, ...] = ()


class StepFinished(Value):
    """Record settled generation independently from tool execution and delivery."""

    kind: Literal["step.finished"] = "step.finished"
    run_id: str
    step_id: str
    call_id: str
    result_ref: str
    finish: Literal["complete", "truncated", "filtered"]
    calls: tuple[CallInfo, ...]


class StepFailed(Value):
    """Record why a model step stopped without replaying the supplier request."""

    kind: Literal["step.failed"] = "step.failed"
    run_id: str
    step_id: str
    code: str
    call_id: str | None = None
    result_ref: str | None = None


class BatchRejected(Value):
    """Record that no tool in a syntactically invalid response was executed."""

    kind: Literal["batch.rejected"] = "batch.rejected"
    run_id: str
    step_id: str
    code: str


class ToolReviewed(Value):
    """Persist one automatic review result before any reviewed tool can start."""

    kind: Literal["tool.reviewed"] = "tool.reviewed"
    run_id: str
    step_id: str
    call_id: str
    tool: ToolInfo
    decision: Literal["allow", "deny", "failed"]
    material_ref: str = Field(pattern=r"^[0-9a-f]{64}$")


class ToolStarted(Value):
    """Persist one normalized business intent before its handler can run."""

    kind: Literal["tool.started"] = "tool.started"
    run_id: str
    step_id: str
    call_id: str
    tool: ToolInfo
    invocation_ref: str


class ToolFinished(Value):
    """Retain actual or explicitly unexecuted outcomes after tool handling."""

    kind: Literal["tool.finished"] = "tool.finished"
    run_id: str
    step_id: str
    call_id: str
    tool: ToolInfo
    started: bool
    status: Literal["success", "not_executed", "failed", "unknown", "cancelled"]
    execution_ref: str


class ToolTaskStarted(Value):
    """Persist one bounded background task independently from its Run call."""

    kind: Literal["tool.task.started"] = "tool.task.started"
    run_id: str
    step_id: str
    call_id: str
    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    tool: ToolInfo
    invocation_ref: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    generation: int = Field(ge=0)
    sources: tuple[MessageRef, ...]

    @model_validator(mode="after")
    def action_has_review(self) -> ToolTaskStarted:
        """Require a bound approved review before a background action is accepted."""
        if self.tool.effects == "action" and self.review_ref is None:
            reason = "后台行动必须关联已通过的 Review"
            raise ValueError(reason)
        return self


class ToolTaskCompleted(Value):
    """Persist one background result or interruption without replaying work."""

    kind: Literal["tool.task.completed"] = "tool.task.completed"
    run_id: str
    step_id: str
    call_id: str
    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    status: Literal["success", "failed", "unknown", "cancelled", "interrupted"]
    result_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    code: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def result_matches_status(self) -> ToolTaskCompleted:
        """Require a result material only when a handler returned an output."""
        if (self.status in {"success", "failed", "unknown"}) != (
            self.result_ref is not None
        ):
            raise ValueError("后台任务状态与结果材料不一致")
        return self


class OutboundRequested(Value):
    """Record a scoped send intent before contacting the platform."""

    kind: Literal["outbound.requested"] = "outbound.requested"
    run_id: str
    step_id: str
    call_id: str
    outbound_id: str
    content_ref: str
    fingerprint: str


class DeliveryObserved(Value):
    """Keep platform acceptance distinct from run and model completion."""

    kind: Literal["delivery.observed"] = "delivery.observed"
    run_id: str
    step_id: str
    call_id: str
    outbound_id: str
    status: Literal["sent", "failed", "unknown"]
    messages: tuple[MessageRef, ...] = ()
    code: str | None = None


Fact = Annotated[
    InputAccepted
    | InteractionAccepted
    | InputsStopped
    | InputsAssessed
    | InputsInvalidated
    | AttentionStarted
    | AttentionConfigured
    | JudgmentRequested
    | JudgmentObserved
    | WatchdogRequested
    | WatchdogObserved
    | RunStarted
    | RunSteered
    | RunEnded
    | ContextCommitted
    | ContextCompacted
    | ContextChanged
    | StepStarted
    | StepFinished
    | StepFailed
    | BatchRejected
    | ToolReviewed
    | ToolStarted
    | ToolFinished
    | ToolTaskStarted
    | ToolTaskCompleted
    | OutboundRequested
    | DeliveryObserved,
    Field(discriminator="kind"),
]
PAGE_LIMIT = 200


class AIEvent(Value):
    """Retain an ordered, versioned execution fact independently from telemetry."""

    id: int = Field(ge=1)
    channel_id: int = Field(ge=1)
    seq: int = Field(ge=1)
    version: Literal[1] = 1
    created_at_ms: int
    fact: Fact
