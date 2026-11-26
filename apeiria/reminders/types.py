"""Define reminder values and the consumer-facing reminder contract."""

from collections.abc import Awaitable, Callable
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from apeiria.messaging import Channel, Message, MessageRef, Origin, Outbound


class ReminderError(ValueError):
    """Reject a reminder request that lacks valid facts or current authority."""


class ReminderView(BaseModel):
    """Return one detached reminder definition and its current occurrence state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    due_at_ms: int
    text: str
    state: str


Sender = Callable[[Channel, str, Origin, MessageRef | None], Awaitable[Outbound]]


class ReminderCommands(Protocol):
    """Expose the reminder operations used by native command handlers."""

    async def create(
        self, reference: MessageRef, due_at_ms: int, text: str
    ) -> ReminderView:
        """Create a same-conversation reminder from a committed human message."""
        ...

    async def list(self, channel_id: int, creator: str) -> tuple[ReminderView, ...]:
        """List only the current creator's reminders in one conversation."""
        ...

    async def cancel(self, task_id: str, channel_id: int, creator: str) -> bool:
        """Cancel an unclaimed reminder for its creator and conversation."""
        ...


class ReminderRuntime(Protocol):
    """Expose scheduling lifecycle owned by the assembled application."""

    async def start(self) -> None:
        """Start native scheduling after interrupted effects are settled."""
        ...

    async def close(self) -> None:
        """Stop scheduling and join an active delivery."""
        ...

    def wake(self) -> None:
        """Wake scheduling after the native driver becomes available."""
        ...


class ReminderService(ReminderCommands, ReminderRuntime, Protocol):
    """Expose reminder commands and the scheduling lifecycle to the composition root."""


class ReminderMessageFacts(Protocol):
    """Expose only the committed message facts used by reminder delivery."""

    async def resolve(self, reference: MessageRef) -> Message:
        """Read a current message after checking its complete identity."""
        ...

    async def get_channel(self, channel_id: int) -> Channel | None:
        """Read a conversation without creating it."""
        ...
