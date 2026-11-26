"""Expose bounded read projections of persisted Harness facts."""

from typing import Literal

from pydantic import Field, JsonValue, model_validator

from apeiria.messaging import InteractionRef, MessageRef

from .attention import AttentionConfiguration, AttentionPacing
from .base import Value
from .facts import (
    AssessmentOutcome,
    AttentionStarted,
    InputCue,
    Outcome,
    ToolInfo,
)
from .personas import RunContext, ScheduledTask


class EventCheckpoint(Value):
    """Capture the minimal channel state needed after expiring old event facts."""

    version: Literal[1] = 1
    channel_id: int = Field(ge=1)
    through_seq: int = Field(ge=1)
    through_event_id: int = Field(ge=1)
    attention: AttentionConfiguration
    context: ConversationContext | None = None
    stopped_before_seq: int = Field(default=0, ge=0)
    pacing: AttentionPacing | None = None
    last_sent_at_ms: int | None = Field(default=None, ge=0)


class Opportunity(Value):
    """Return an attention fact with its actual observed completion state."""

    channel_id: int = Field(ge=1)
    started: AttentionStarted
    started_at_ms: int = Field(ge=0)
    outcome: Literal["checking"] | AssessmentOutcome = "checking"
    ended_at_ms: int | None = Field(default=None, ge=0)
    retention_at_ms: int | None = Field(default=None, ge=0)


class BackgroundTaskResult(Value):
    """Return one detached task state and its authorized result projection."""

    task_id: str
    call_id: str
    tool: ToolInfo
    origin_run_id: str
    generation: int = Field(ge=0)
    sources: tuple[MessageRef, ...]
    status: Literal[
        "running", "success", "failed", "unknown", "cancelled", "interrupted"
    ]
    result_ref: str | None = None
    output: JsonValue = None
    consumed_by_step: str | None = None


class Input(Value):
    """Expose a pending input or its claimed processing association."""

    reference: MessageRef
    accepted_seq: int = Field(ge=1)
    assessment_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    status: Literal["pending", "claimed", "settled"]
    run_id: str | None = None
    cue: InputCue = "direct"
    ready: bool = True
    prefix: str | None = Field(default=None, min_length=1, max_length=65536)


class InteractionInput(Value):
    """Expose a pending or claimed interaction trigger without message identity."""

    reference: InteractionRef
    accepted_seq: int = Field(ge=1)
    assessment_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    status: Literal["pending", "claimed", "settled"]
    run_id: str | None = None
    ready: bool = False


class Run(Value):
    """Expose run processing facts, never a platform delivery receipt."""

    id: str
    channel_id: int
    context: RunContext
    inputs: tuple[MessageRef, ...]
    interactions: tuple[InteractionRef, ...] = ()
    tasks: tuple[ScheduledTask, ...] = ()
    status: Literal["running"] | Outcome
    started_at_ms: int
    ended_at_ms: int | None = None
    retention_at_ms: int | None = None


class ChannelState(Value):
    """Reconstruct channel state solely from its validated execution facts."""

    channel_id: int
    last_seq: int
    inputs: tuple[Input, ...]
    interaction_inputs: tuple[InteractionInput, ...] = ()
    runs: tuple[Run, ...]
    context: ConversationContext | None = None
    stopped_before_seq: int = Field(default=0, ge=0)
    opportunities: tuple[Opportunity, ...] = ()
    attention: AttentionConfiguration | None = None


class ConversationContext(Value):
    """Expose the current bounded cursor and immutable turn references."""

    channel_id: int = Field(ge=1)
    mode: Literal["session", "heuristic"] = "session"
    generation: int = Field(default=0, ge=0)
    revision: int = Field(default=0, ge=0)
    cursor_id: int = Field(default=0, ge=0)
    cursor_seq: int = Field(default=0, ge=0)
    persona_id: str | None = Field(default=None, min_length=1, max_length=128)
    discard_before_seq: int = Field(default=0, ge=0)
    turns: tuple[str, ...] = ()
    represented: tuple[MessageRef, ...] = ()
    outbound_ids: tuple[str, ...] = ()
    turn_sources: tuple[tuple[MessageRef, ...], ...] = ()

    @model_validator(mode="after")
    def aligned_turns(self) -> ConversationContext:
        """Keep the content and source projections positionally consistent."""
        if len(self.turns) != len(self.turn_sources):
            raise ValueError("会话上下文材料和来源索引数量不匹配")
        return self


ChannelState.model_rebuild()
EventCheckpoint.model_rebuild()
