"""Define the consumer contracts of the Harness runtime and read plane."""

from typing import TYPE_CHECKING, Literal, Protocol

from apeiria.harness.types import (
    AttentionConfiguration,
    AttentionOverride,
    AttentionPolicy,
    Input,
    InputCue,
    InteractionInput,
    Persona,
    PersonaDraft,
    PersonaSelection,
    PersonaState,
    Settings,
)
from apeiria.messaging import InteractionRef, MessageRef
from apeiria.platforms import PlatformIdentity

if TYPE_CHECKING:
    from apeiria.harness.facts.observations import (
        DailyObservation,
        DailyObservationFilters,
        ReplyFailure,
        RunObservation,
    )
    from apeiria.harness.facts.run_material_view import RunMaterialChunk
    from apeiria.harness.facts.run_trace import RunTracePage
    from apeiria.harness.tasks.agent import AgentTaskView

__all__ = [
    "AgentAdmission",
    "AgentControl",
    "AgentInspection",
    "AgentStatus",
    "AgentSurface",
    "AttentionAdmin",
    "PersonaAdmin",
    "ScheduledTasks",
    "SuperuserAuthority",
]


class SuperuserAuthority(Protocol):
    """Answer whether one platform identity currently holds superuser authority."""

    def allows(self, identity: PlatformIdentity) -> bool:
        """Return whether the identity is an application superuser right now."""
        ...


class AgentStatus(Protocol):
    """Report the admission and running limits captured at assembly."""

    @property
    def enabled(self) -> bool:
        """Report whether this process accepts new agent work."""
        ...

    @property
    def settings(self) -> Settings:
        """Return the exact settings captured by this running instance."""
        ...


class AgentAdmission(Protocol):
    """Commit inbound triggers before any worker observes them."""

    async def submit(
        self,
        reference: MessageRef,
        *,
        cue: InputCue = "direct",
        prefixes: tuple[str, ...] = (),
    ) -> Input:
        """Commit admission before waking a worker."""
        ...

    async def submit_interaction(self, reference: InteractionRef) -> InteractionInput:
        """Admit one persisted Bot-directed interaction as a trigger."""
        ...


class AgentControl(Protocol):
    """Serialize conversation control against active channel work."""

    async def stop(self, boundary: MessageRef) -> bool:
        """Cancel current channel work and persist a cutoff for pending input."""
        ...

    async def reset_context(self, boundary: MessageRef) -> bool:
        """Clear active session context while retaining persona and messages."""
        ...

    async def compact_context(
        self, boundary: MessageRef
    ) -> Literal["summarized", "preserved", "not_needed"]:
        """Compact the latest unchanged session context at a safe boundary."""
        ...

    async def choose_persona(
        self, boundary: MessageRef, persona_id: str | None
    ) -> bool:
        """Bind one persona to the channel or restore default following."""
        ...

    async def persona_state(self, channel_id: int) -> PersonaState:
        """Return the channel's explicit persona or its current global default."""
        ...


class PersonaAdmin(Protocol):
    """Read and edit persona definitions without starting execution."""

    async def list_personas(
        self, *, after: str = "", limit: int = 100
    ) -> tuple[Persona, ...]:
        """Page definitions by stable identity."""
        ...

    async def get_persona(self, identity: str) -> Persona | None:
        """Read one exact identity without falling back to another persona."""
        ...

    async def resolve_persona(self, selector: str) -> Persona:
        """Resolve an exact ID, then an unambiguous exact title."""
        ...

    async def create_persona(
        self, draft: PersonaDraft, *, operation_id: str | None = None
    ) -> Persona:
        """Create or reconcile one submission under a stable operation key."""
        ...

    async def edit_persona(
        self, identity: str, draft: PersonaDraft, *, expected_revision: int
    ) -> Persona:
        """Save a definition without changing identity or default selection."""
        ...

    async def set_default_persona(
        self, identity: str, *, expected_revision: int
    ) -> PersonaSelection:
        """Change the global selection only at the captured revision."""
        ...

    async def default_persona(self) -> PersonaSelection:
        """Read the current global selection and its revision."""
        ...

    async def persona_operation(self, operation_id: str) -> Persona | None:
        """Resolve one create result by its exact idempotency key."""
        ...


class AttentionAdmin(Protocol):
    """Read and replace per-channel attention overrides."""

    def attention_defaults(self) -> AttentionPolicy:
        """Read the process-wide defaults used by the next reservation."""
        ...

    async def attention_configuration(self, channel_id: int) -> AttentionConfiguration:
        """Read one channel's stored overrides and revision."""
        ...

    async def configure_attention(
        self,
        channel_id: int,
        overrides: AttentionOverride,
        *,
        expected_revision: int,
    ) -> AttentionConfiguration:
        """Replace both nullable choices at the revision the editor read."""
        ...


class ScheduledTasks(Protocol):
    """Manage one conversation's durable scheduled agent tasks."""

    async def create_task(
        self, source: MessageRef, due_at_ms: int, instruction: str
    ) -> AgentTaskView:
        """Create one authorized task for the persisted human source."""
        ...

    async def list_tasks(
        self, channel_id: int, creator: str
    ) -> tuple[AgentTaskView, ...]:
        """Read only the invoking creator's pending tasks."""
        ...

    async def cancel_task(self, identity: str, channel_id: int, creator: str) -> bool:
        """Cancel one task owned by the invoking creator."""
        ...

    def wake_task_channel(self, channel_id: int) -> None:
        """Wake the conversation after a task change without owning its queue."""
        ...


class AgentInspection(Protocol):
    """Read bounded execution facts without controlling the runtime."""

    async def runs(
        self,
        *,
        channel_id: int | None = None,
        before: tuple[int, str] | None = None,
        limit: int = 50,
    ) -> tuple[RunObservation, ...]:
        """Read a finite page of unexpired run summaries."""
        ...

    async def reply_failures(
        self, channel_id: int, message_ids: tuple[int, ...]
    ) -> tuple[ReplyFailure, ...]:
        """Read confirmed failures linked to specific input messages."""
        ...

    async def daily(
        self, filters: DailyObservationFilters
    ) -> tuple[DailyObservation, ...]:
        """Read a finite, identity-free aggregate page."""
        ...

    async def run_summary(self, run_id: str) -> RunObservation | None:
        """Read one exact retained summary."""
        ...

    async def trace(
        self, run_id: str, *, after: int = 0, limit: int = 100
    ) -> RunTracePage:
        """Read a bounded timeline projection for one exact run."""
        ...

    async def model_material(
        self,
        run_id: str,
        step_id: str,
        part: Literal["input", "parameters", "output"],
        *,
        offset: int = 0,
        length: int,
    ) -> RunMaterialChunk:
        """Read one model request or response part under its run ownership."""
        ...

    async def tool_call_material(
        self,
        run_id: str,
        step_id: str,
        call_id: str,
        part: Literal["review", "arguments", "execution", "result"],
        *,
        offset: int = 0,
        length: int,
    ) -> RunMaterialChunk:
        """Read one tool-call material without replaying the handler."""
        ...


class AgentSurface(
    AgentStatus,
    AgentAdmission,
    AgentControl,
    PersonaAdmin,
    AttentionAdmin,
    ScheduledTasks,
    Protocol,
):
    """Aggregate the control-plane roles for web and plugin composition."""
