"""Expose the stable public contract for declaring and running Harness tools.

External plugins and application built-ins share this surface. Registration and
execution internals stay in the sibling private modules.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from inspect import signature
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    Protocol,
    cast,
    get_type_hints,
    runtime_checkable,
)

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from apeiria.harness.types import (
    AgentRole,
    DeliveryReceipt,
    Err,
    HarnessError,
    InteractionReceipt,
    Ok,
    Result,
    ToolFailure,
    ToolResult,
    ToolResultSearch,
    ToolResultSlice,
)

if TYPE_CHECKING:
    from apeiria.harness.types import ScheduledTask
    from apeiria.messaging import (
        Channel,
        FormattedMarkdown,
        MemberDirectory,
        Message,
        MessageDraft,
        MessageRef,
        PokeRequest,
        ReactionRequest,
        ReplyChain,
    )


MAX_OBSERVATION_KIND = 128


class Notice(BaseModel):
    """Bind the exact pre-execution communication and its optional review facts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1, max_length=65536)
    evidence: JsonValue = None


@dataclass(frozen=True, slots=True)
class ConfirmedNotice:
    """Expose the reviewed content and its confirmed delivery to the handler."""

    notice: Notice
    delivery: DeliveryReceipt
    review_ref: str


type NoticeProvider[P: BaseModel] = Callable[[P, ToolContext], Awaitable[Notice | None]]


def bind[P: BaseModel, T: BaseModel](
    handler: Callable[..., Awaitable[ToolResult[T]]],
    **dependencies: object,
) -> Callable[[P, ToolContext], Awaitable[ToolResult[T]]]:
    """Bind owner dependencies while retaining the original two-argument contract."""

    async def bound(arguments: P, context: ToolContext) -> ToolResult[T]:
        """Call the owner-bound handler without widening model arguments."""
        return await handler(arguments, context, **dependencies)

    source = cast("Any", handler)
    hints = get_type_hints(handler, include_extras=True)
    parameters = tuple(signature(handler).parameters)
    bound.__annotations__ = {
        "arguments": hints[parameters[0]],
        "context": hints[parameters[1]],
        "return": hints["return"],
    }
    bound.__module__ = source.__module__
    bound.__qualname__ = source.__qualname__
    return bound


class ToolRegistrationError(HarnessError):
    """Report a stable declaration failure without exposing execution internals."""


@dataclass(frozen=True, slots=True)
class ToolObservation:
    """Describe one external effect reported by a trusted tool handler.

    ``kind`` is namespaced by the declaring owner (for example
    ``"my_plugin.file_written"``). ``data`` is the bounded payload attached to
    the durable observation; it must not repeat the kind key.
    """

    kind: str
    data: Mapping[str, JsonValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject malformed kinds and make the payload immutable."""
        if (
            not isinstance(self.kind, str)
            or not 1 <= len(self.kind) <= MAX_OBSERVATION_KIND
            or not all(
                character.isalnum() or character in "._:-" for character in self.kind
            )
        ):
            reason = "工具观察类型必须是 1 到 128 个安全字符"
            raise ValueError(reason)
        if "kind" in self.data:
            reason = "工具观察 payload 不能重复 kind"
            raise ValueError(reason)
        object.__setattr__(self, "data", MappingProxyType(dict(self.data)))


@dataclass(frozen=True, slots=True)
class DeliveryObservation:
    """Report one platform delivery observed outside the business result."""

    delivery: Literal["sent", "failed", "unknown"]
    message: MessageRef | None = None
    kind: str = "message"


@runtime_checkable
class ToolObservations(Protocol):
    """Record external effects independently from the business result."""

    def effect(self, effect: ToolObservation) -> None:
        """Retain an effect that already happened or was requested."""
        ...

    def feedback(self, feedback: DeliveryObservation) -> None:
        """Retain one platform delivery observation."""
        ...

    def unknown(self) -> None:
        """Mark the external effect as unconfirmed without changing business status."""
        ...


@runtime_checkable
class MessageCapabilities(Protocol):
    """Expose bounded current-conversation reads and controlled sends."""

    async def read(self, reference: MessageRef) -> Message:
        """Resolve one current-conversation message reference."""
        ...

    async def inspect(self, reference: MessageRef) -> Message:
        """Inspect current-scope facts and invalidation state."""
        ...

    async def thread(self, reference: MessageRef, max_depth: int = 3) -> ReplyChain:
        """Trace bounded reply ancestors."""
        ...

    async def members(self) -> MemberDirectory:
        """Query the current group's bounded native member directory."""
        ...

    def role_for(self, message: Message) -> AgentRole | None:
        """Resolve an eligible current-channel human's Agent role."""
        ...

    async def send(
        self, message: MessageDraft | FormattedMarkdown | str
    ) -> ToolResult[DeliveryReceipt]:
        """Send one visible message through the controlled action boundary."""
        ...


@runtime_checkable
class InteractionCapabilities(Protocol):
    """Expose controlled reactions and pokes in the current conversation."""

    async def react(self, request: ReactionRequest) -> ToolResult[InteractionReceipt]:
        """Apply one reaction when the declaration permits an action."""
        ...

    async def poke(self, request: PokeRequest) -> ToolResult[InteractionReceipt]:
        """Apply one poke when the declaration permits an action."""
        ...


@runtime_checkable
class ToolTaskCapabilities(Protocol):
    """Expose bounded reads and cancellation for tasks owned by the current Run."""

    async def wait(
        self,
        task_id: str,
        timeout: float,  # noqa: ASYNC109 - bounded tool parameter.
    ) -> Literal["completed", "running"]:
        """Wait for completion or the next accepted input."""
        ...

    async def read(self, task_id: str, start: int, length: int) -> ToolResultSlice:
        """Read a bounded range from a task result."""
        ...

    async def cancel(self, task_id: str) -> bool:
        """Cancel one exact task and wait for settlement."""
        ...


@runtime_checkable
class ToolContext(Protocol):
    """Bind one tool invocation to its identity facts and finite capabilities.

    This protocol is the only context shape an author may rely on. Private
    execution fields are deliberately absent.
    """

    @property
    def confirmed_notice(self) -> ConfirmedNotice | None:
        """Return the notice confirmed and bound to this execution."""
        ...

    @property
    def run_id(self) -> str:
        """Return the persisted Run identity."""
        ...

    @property
    def call_id(self) -> str:
        """Return the exact tool call identity."""
        ...

    @property
    def channel(self) -> Channel:
        """Return the current channel."""
        ...

    @property
    def inputs(self) -> tuple[MessageRef, ...]:
        """Return formal trigger sources."""
        ...

    @property
    def background(self) -> tuple[MessageRef, ...]:
        """Return background result sources."""
        ...

    @property
    def tasks(self) -> tuple[ScheduledTask, ...]:
        """Return scheduled-task input facts."""
        ...

    @property
    def deadline(self) -> float:
        """Return the monotonic execution deadline."""
        ...

    @property
    def cancelled(self) -> asyncio.Event:
        """Return the cooperative cancellation signal."""
        ...

    @property
    def messages(self) -> MessageCapabilities:
        """Return scoped message capabilities."""
        ...

    @property
    def interactions(self) -> InteractionCapabilities:
        """Return scoped interaction capabilities."""
        ...

    @property
    def tool_tasks(self) -> ToolTaskCapabilities:
        """Return scoped background-task capabilities."""
        ...

    @property
    def observations(self) -> ToolObservations:
        """Return the per-invocation observation sink."""
        ...

    def check(self) -> None:
        """Reject cooperative cancellation or an expired execution."""
        ...


class ToolRegistry(Protocol):
    """Declare tools for one owner without exposing registration internals."""

    @property
    def owner(self) -> str:
        """Return the fixed owner applied to declarations from this registry."""
        ...

    def tool[P: BaseModel, T: BaseModel](  # noqa: PLR0913 - declarative fields.
        self,
        name: str,
        *,
        description: str,
        effects: Literal["read", "action"],
        required_role: AgentRole | Callable[[P], AgentRole] = "user",
        review: bool | Callable[[P], bool] = False,
        render: Callable[[T], str] | None = None,
        background: bool = False,
        repeatable: bool = False,
        exclusive: bool = False,
        available: bool | Callable[[], Awaitable[bool]] = True,
        notice: NoticeProvider[P] | None = None,
    ) -> Callable[
        [Callable[[P, ToolContext], Awaitable[ToolResult[T]]]],
        Callable[[P, ToolContext], Awaitable[ToolResult[T]]],
    ]:
        """Declare one typed tool and return the original handler."""
        ...


__all__ = [
    "AgentRole",
    "ConfirmedNotice",
    "DeliveryObservation",
    "DeliveryReceipt",
    "Err",
    "InteractionCapabilities",
    "InteractionReceipt",
    "MessageCapabilities",
    "Notice",
    "NoticeProvider",
    "Ok",
    "Result",
    "ToolContext",
    "ToolFailure",
    "ToolObservation",
    "ToolObservations",
    "ToolRegistrationError",
    "ToolRegistry",
    "ToolResult",
    "ToolResultSearch",
    "ToolResultSlice",
    "ToolTaskCapabilities",
    "bind",
]
