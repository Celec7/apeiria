"""Define the narrow internal ports consumed by tool capabilities."""

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from apeiria.messaging import FormattedMarkdown, MessageDraft

ActionMessage = MessageDraft | FormattedMarkdown | str

if TYPE_CHECKING:
    from pydantic import BaseModel, JsonValue

    from apeiria.harness.types import (
        AgentRole,
        Invocation,
        ReviewObservation,
        TaskWaitStatus,
        ToolOutput,
        ToolResultSearch,
        ToolResultSlice,
    )
    from apeiria.messaging import (
        Channel,
        MemberDirectory,
        Message,
        MessageRef,
        PokeRequest,
        ReactionRequest,
        ReplyChain,
    )

    from .context import ContextFactory, ToolCallContext
    from .definitions import BackgroundHandler


@runtime_checkable
class MessagePort(Protocol):
    """Read current-channel facts owned by the messaging subsystem."""

    async def read(self, reference: MessageRef) -> Message:
        """Resolve one reference inside the execution's channel."""
        ...

    async def inspect(self, reference: MessageRef) -> Message:
        """Read current facts and invalidation state for one reference."""
        ...

    async def thread(self, reference: MessageRef, max_depth: int) -> ReplyChain:
        """Trace bounded reply ancestors."""
        ...

    async def members(self, channel: Channel) -> MemberDirectory:
        """Read the current group's bounded member directory."""
        ...

    def role_for(self, message: Message) -> AgentRole | None:
        """Resolve one eligible current-channel human's Agent role."""
        ...


@runtime_checkable
class ActionPort(Protocol):
    """Apply a reviewed external action at the platform boundary."""

    async def send(self, message: ActionMessage) -> ToolOutput:
        """Send one visible message and report its platform acceptance."""
        ...

    async def react(self, request: ReactionRequest) -> ToolOutput:
        """Apply one reaction and report its platform acceptance."""
        ...

    async def poke(self, request: PokeRequest) -> ToolOutput:
        """Apply one poke and report its platform acceptance."""
        ...


@runtime_checkable
class TaskPort(Protocol):
    """Own background task admission, reads and cancellation for one Run."""

    async def start(
        self,
        invocation: Invocation,
        handler: BackgroundHandler,
        arguments: BaseModel,
        context: ToolCallContext,
        review: ReviewObservation | None,
        contexts: ContextFactory,
    ) -> str:
        """Persist and schedule one background task."""
        ...

    async def wait(
        self,
        task_id: str,
        timeout: float,  # noqa: ASYNC109 - bounded tool parameter.
        yield_event: object | None,
    ) -> TaskWaitStatus:
        """Wait for completion or the next safe point."""
        ...

    async def read(self, task_id: str, start: int, length: int) -> ToolResultSlice:
        """Read a bounded result range."""
        ...

    async def cancel(self, task_id: str) -> bool:
        """Cancel one exact task and wait for settlement."""
        ...


@runtime_checkable
class FinishPort(Protocol):
    """Settle the core end-turn check for one call."""

    async def check(self) -> ToolOutput:
        """Return an unexecuted rejection while background work is pending."""
        ...


@runtime_checkable
class ContentPort(Protocol):
    """Read and retain bounded tool results and materials for one Run."""

    async def read_tool_result(
        self, run_id: str, reference: str, *, start: int = 0, length: int = 2048
    ) -> ToolResultSlice | None:
        """Read a bounded character range under the owning run's retention hold."""
        ...

    async def search_tool_result(
        self,
        run_id: str,
        reference: str,
        query: str,
        *,
        start: int = 0,
        around: int = 80,
    ) -> ToolResultSearch | None:
        """Find bounded exact-text matches without rerunning a tool."""
        ...

    async def store_tool_material(
        self, run_id: str, format_: str, value: dict[str, JsonValue]
    ) -> str:
        """Store bounded tool-owned content and return its opaque reference."""
        ...

    async def read_tool_material(
        self, run_id: str, reference: str, format_: str
    ) -> dict[str, JsonValue] | None:
        """Read detached tool material through the owning Run's current hold."""
        ...


__all__ = [
    "ActionMessage",
    "ActionPort",
    "ContentPort",
    "FinishPort",
    "MessagePort",
    "TaskPort",
]
