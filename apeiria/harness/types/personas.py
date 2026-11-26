"""Capture persona definitions, run identity and instruction provenance."""

import hashlib
from typing import Literal

from pydantic import Field, model_validator

from apeiria.messaging import MessageRef

from .base import Value
from .errors import HarnessError

DEFAULT_PERSONA = "你是一个友善的网友。"


def body_version(body: str) -> str:
    """Identify actual persona instructions consistently at snapshot and claim."""
    return hashlib.sha256(body.encode()).hexdigest()


class PersonaDraft(Value):
    """Accept only the user-visible title and the actual model instruction body."""

    title: str = Field(min_length=1, max_length=128)
    body: str = Field(min_length=1, max_length=65536)


class Persona(PersonaDraft):
    """Expose stable identity and optimistic revision as program-owned metadata."""

    id: str
    revision: int = Field(ge=1)

    @property
    def body_version(self) -> str:
        """Fingerprint the model instructions without making title edits behavioral."""
        return body_version(self.body)


class PersonaSelection(Value):
    """Pair the global choice with its revision for atomic run preparation."""

    persona: Persona
    revision: int = Field(ge=1)


class PersonaState(Value):
    """Show one conversation's selected persona and whether it follows default."""

    persona: Persona
    follows_default: bool


class PersonaConflictError(HarnessError):
    """Reject stale edits rather than replacing someone else's definition."""


class PersonaAmbiguousError(HarnessError):
    """Require explicit identity when several definitions have the same title."""


class RunContext(Value):
    """Capture the context identity that owns a run's interpretation of inputs."""

    mode: Literal["session", "heuristic"] = "session"
    generation: int = Field(default=0, ge=0)
    context_revision: int = Field(default=0, ge=0)
    context_turn_count: int = Field(default=0, ge=0)
    cursor_id: int = Field(default=0, ge=0)
    cursor_seq: int = Field(default=0, ge=0)
    discard_before_seq: int = Field(default=0, ge=0)
    persona: str = Field(default="default", min_length=1, max_length=128)
    persona_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    persona_binding: str | None = Field(default=None, min_length=1, max_length=128)
    persona_default_revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def persona_selection(self) -> RunContext:
        """Keep explicit session binding separate from the global default choice."""
        if self.persona_binding is not None:
            if self.persona != self.persona_binding:
                raise ValueError("会话人格绑定与本轮人格不一致")
            if self.persona_default_revision is not None:
                raise ValueError("显式会话人格不能同时使用全局默认版本")
        return self


class ScheduledTask(Value):
    """Freeze one authorized scheduled instruction inside an AI execution fact."""

    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    version: int = Field(ge=1)
    channel_id: int = Field(ge=1)
    creator: str = Field(min_length=1, max_length=512)
    source: MessageRef
    due_at_ms: int = Field(ge=0)
    instruction: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def source_scope(self) -> ScheduledTask:
        """Bind the authorizing source to the task's immutable conversation."""
        if self.source.channel_id != self.channel_id:
            raise ValueError("定时任务来源必须属于目标会话")
        return self


class PersonaBinding(Value):
    """Identify the instructions and selection used by a participation decision."""

    persona: str = Field(min_length=1, max_length=128)
    body_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding: str | None = Field(default=None, min_length=1, max_length=128)
    default_revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def selection(self) -> PersonaBinding:
        """Require exactly one explicit binding or captured global selection."""
        if self.binding is not None:
            if self.binding != self.persona or self.default_revision is not None:
                raise ValueError("参与判断的会话人格绑定无效")
        elif self.default_revision is None:
            raise ValueError("参与判断缺少默认人格选择版本")
        return self

    def matches(self, context: RunContext) -> bool:
        """Match the exact instruction provenance captured for a formal run."""
        return (
            self.persona == context.persona
            and self.body_version == context.persona_version
            and self.binding == context.persona_binding
            and self.default_revision == context.persona_default_revision
        )
