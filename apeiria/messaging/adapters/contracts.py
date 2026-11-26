"""Define action context values and the small cross-platform action seam."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from apeiria.messaging.adapters.spec import AdapterSpec, SupportContext
from apeiria.messaging.types import (
    MemberDirectory,
    MemberProfile,
    Origin,
    OutboundMention,
    OutboundMentionAll,
    OutboundText,
)
from apeiria.platforms.values import (
    ActorRef,
    MessageAnchor,
    Outcome,
    PlatformKey,
    ReactionSpec,
    SceneRef,
)

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event

type ResolvedPart = OutboundText | OutboundMention | OutboundMentionAll


@dataclass(frozen=True, slots=True)
class NativeHandles:
    """Carry the native Bot and optional live Event across a boundary call."""

    bot: Bot
    event: Event | None = None


@dataclass(frozen=True, slots=True)
class Receipt:
    """Describe one accepted native send and its process-local native result.

    Args:
        external_id: Platform message identity.
        sent_at_ms: Platform timestamp when present.
        reply_to: Native reply identity when present.
        native_handle: Process-local exporter result used only for receipt context.
    """

    external_id: str
    sent_at_ms: int | None = None
    reply_to: str | None = None
    native_handle: object | None = None

    def __post_init__(self) -> None:
        """Reject receipts without a usable platform identity."""
        if not self.external_id:
            raise ValueError


@dataclass(frozen=True, slots=True)
class SendResult:
    """Describe one send attempt without conflating acceptance and history."""

    outcome: Outcome
    receipt: Receipt | None = None
    code: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedAttachment:
    """Carry one opened attachment with bounded content and metadata."""

    attachment_id: str
    name: str
    media_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class ResolvedContent:
    """Carry content after the sender resolved local reply references."""

    content: tuple[ResolvedPart, ...] = ()
    markdown: str | None = None
    attachments: tuple[ResolvedAttachment, ...] = ()

    def __post_init__(self) -> None:
        """Require one content form, allowing text together with attachments."""
        if self.markdown is not None:
            if not self.markdown or self.content or self.attachments:
                raise ValueError
        elif not self.content and not self.attachments:
            raise ValueError


@dataclass(frozen=True, slots=True)
class OperationContext:
    """Bind one platform operation to a scene and optional native handles."""

    platform: PlatformKey
    bot_id: str
    scene: SceneRef
    handles: NativeHandles
    receipt: Receipt | None = None

    def __post_init__(self) -> None:
        """Reject contexts without a physical bot identity."""
        if not self.bot_id:
            raise ValueError

    def support_context(self) -> SupportContext:
        """Select the receipt, event or persisted-anchor support path."""
        if self.receipt is not None:
            return "receipt"
        if self.handles.event is not None:
            return "event"
        return "anchor"


@dataclass(frozen=True, slots=True)
class SendContext(OperationContext):
    """Add reply, source and producer facts to one send attempt."""

    reply: MessageAnchor | None = None
    source: MessageAnchor | None = None
    origin: Origin = field(default_factory=Origin)


@dataclass(frozen=True, slots=True)
class RoleView:
    """Expose one verified role with its numeric authority level."""

    level: int
    name: str | None = None


@dataclass(frozen=True, slots=True)
class ReactionPlan:
    """Carry a platform-validated reaction target and native reaction value."""

    anchor: MessageAnchor
    reaction: ReactionSpec


class PlatformActions(Protocol):
    """Expose the small action surface shared by cross-platform consumers."""

    spec: AdapterSpec

    async def send(self, ctx: SendContext, content: ResolvedContent) -> SendResult:
        """Send one resolved content value once."""
        ...

    async def recall(self, ctx: OperationContext, target: MessageAnchor) -> Outcome:
        """Delete one message using its typed anchor."""
        ...

    async def react(
        self,
        ctx: OperationContext,
        target: MessageAnchor,
        reaction: ReactionSpec,
    ) -> Outcome:
        """Apply one native reaction change."""
        ...

    async def poke(self, ctx: OperationContext, target: ActorRef) -> Outcome:
        """Nudge one current-conversation actor."""
        ...

    async def feedback(self, ctx: OperationContext, *, success: bool) -> Outcome:
        """Apply one optional native command-feedback reaction."""
        ...

    async def query_member(
        self, ctx: OperationContext, user: ActorRef
    ) -> MemberProfile | None:
        """Read one verified current member."""
        ...

    async def query_members(self, ctx: OperationContext) -> MemberDirectory:
        """Read one bounded member directory with completeness evidence."""
        ...

    async def query_role(
        self, ctx: OperationContext, user: ActorRef
    ) -> RoleView | None:
        """Read one current member's role."""
        ...


__all__ = [
    "NativeHandles",
    "OperationContext",
    "PlatformActions",
    "ReactionPlan",
    "Receipt",
    "ResolvedAttachment",
    "ResolvedContent",
    "ResolvedPart",
    "RoleView",
    "SendContext",
    "SendResult",
]
