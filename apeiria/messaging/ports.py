"""Define the consumer-facing messaging and attachment contracts."""

from collections.abc import AsyncGenerator, AsyncIterable
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from apeiria.messaging.types import (
    Channel,
    ChannelKey,
    ChannelKind,
    ChannelProfile,
    HistoryStorage,
    IdentityProfile,
    Interaction,
    InteractionRef,
    MemberDirectory,
    Message,
    MessageRef,
    NewInteraction,
    NewMessage,
    NewRecall,
    Observation,
    Recall,
    Recorded,
    ReplyChain,
    ReplyThread,
)

if TYPE_CHECKING:
    from apeiria.messaging.attachments.content import AttachmentContentContext
    from apeiria.messaging.attachments.types import (
        Attachment,
        AttachmentPage,
        AttachmentStorage,
    )
    from apeiria.messaging.subjects import Subjects

__all__ = [
    "AttachmentReader",
    "AttachmentStatistics",
    "AttachmentStore",
    "AttachmentWriter",
    "ChannelCatalog",
    "ChannelDirectory",
    "ChannelWriter",
    "InteractionReader",
    "MessageReader",
    "MessageService",
    "MessageStatistics",
    "MessageStream",
    "MessageWriter",
    "ProfileWriter",
]


@runtime_checkable
class ProfileWriter(Protocol):
    """Expose current presentation profiles to the native ingress boundary."""

    async def channel_profile(self, channel_id: int) -> ChannelProfile | None:
        """Read one conversation profile."""
        ...

    async def save_channel_profile(self, value: ChannelProfile) -> None:
        """Replace one conversation profile."""
        ...

    async def identity_profile(
        self, platform: str, bot: str, user: str
    ) -> IdentityProfile | None:
        """Read one identity profile."""
        ...

    async def save_identity_profile(self, value: IdentityProfile) -> None:
        """Replace one identity profile."""
        ...


class ChannelDirectory(Protocol):
    """Expose conversation identity, member and subject reads."""

    async def get_channel(self, channel_id: int) -> Channel | None:
        """Read a conversation without creating it."""
        ...

    async def members(
        self, channel: Channel, *, fresh: bool = False
    ) -> MemberDirectory:
        """Read the bounded current member snapshot for one conversation."""
        ...

    async def channels(
        self,
        platform: str | None = None,
        *,
        bot: str | None = None,
        kind: ChannelKind | None = None,
        target: str | None = None,
        parent: str | None = None,
        after: int = 0,
        limit: int = 100,
    ) -> tuple[Channel, ...]:
        """Read a bounded conversation page."""
        ...

    async def channel_profiles(
        self, channel_ids: tuple[int, ...]
    ) -> dict[int, ChannelProfile]:
        """Read presentation profiles for the requested conversations."""
        ...

    async def identity_profiles(
        self, values: tuple[tuple[str, str, str], ...]
    ) -> dict[tuple[str, str, str], IdentityProfile]:
        """Read presentation profiles for the requested platform users."""
        ...

    async def subjects(
        self,
        query: str = "",
        *,
        kind: Literal["user", "channel"],
        platform: str | None = None,
        bot: str | None = None,
        limit: int = 50,
    ) -> Subjects:
        """Search known user or conversation candidates."""
        ...

    async def locate(
        self, platform: str, bot: str, external_id: str, *, target: str | None = None
    ) -> tuple[ChannelKey, ...]:
        """Read known scopes for a protocol-addressed message."""
        ...


class ChannelWriter(Protocol):
    """Expose explicit conversation creation for native boundaries."""

    async def ensure_channel(self, key: ChannelKey) -> Channel:
        """Create or read one conversation identity."""
        ...


class ChannelCatalog(ChannelDirectory, ChannelWriter, Protocol):
    """Expose conversation resolution that may create a missing identity."""


class MessageStatistics(Protocol):
    """Expose retained message content counts for administration."""

    async def storage(self) -> HistoryStorage:
        """Read retained message content counts."""
        ...


class MessageReader(Protocol):
    """Expose bounded reads over committed message and recall facts."""

    async def resolve(self, reference: MessageRef) -> Message:
        """Read a current message after checking its complete identity."""
        ...

    async def inspect(self, reference: MessageRef) -> Message:
        """Read an exact reference with current recall and cleanup flags."""
        ...

    async def get(self, message_id: int) -> Message | None:
        """Read one persisted message by identity."""
        ...

    async def quoted(self, reference: MessageRef) -> Message | None:
        """Resolve one explicit same-conversation quote."""
        ...

    async def reply_chain(
        self, reference: MessageRef, *, max_depth: int = 3
    ) -> ReplyChain:
        """Trace explicit reply ancestors with bounded depth."""
        ...

    async def reply_thread(
        self, reference: MessageRef, *, limit: int = 32
    ) -> ReplyThread:
        """Resolve a bounded tree of explicit reply links."""
        ...

    async def lookup(
        self, channel_id: int, ids: tuple[int, ...]
    ) -> tuple[Message, ...]:
        """Read a bounded set of message identities in one conversation."""
        ...

    async def find(
        self, channel: ChannelKey, *, direction: Literal["in", "out"], external_id: str
    ) -> Message | None:
        """Find an external message identity without creating a conversation."""
        ...

    async def history(
        self,
        channel_id: int | None = None,
        *,
        after: int | None = None,
        before: int | None = None,
        limit: int = 100,
        query: str | None = None,
        origin_ref: str | None = None,
    ) -> tuple[Message, ...]:
        """Read chronological history or a literal text search."""
        ...

    async def responses(
        self,
        references: tuple[MessageRef, ...],
        *,
        after: int = 0,
        limit: int = 100,
    ) -> tuple[Message, ...]:
        """Read confirmed output linked to exact valid sources."""
        ...

    async def recalls(
        self, channel_id: int, *, after: int = 0, limit: int = 100
    ) -> tuple[Recall, ...]:
        """Read a bounded deletion evidence page."""
        ...

    async def observations(self, message_id: int) -> tuple[Observation, ...]:
        """Read raw observations for one message."""
        ...

    async def cursor(self) -> int:
        """Return the largest committed message identity."""
        ...

    async def recall_cursor(self) -> int:
        """Return the current deletion evidence cursor."""
        ...


class InteractionReader(Protocol):
    """Expose reads over interactions that have their own durable cursor."""

    async def interactions(
        self, channel_id: int, *, after: int = 0, limit: int = 100
    ) -> tuple[Interaction, ...]:
        """Read a bounded interaction page."""
        ...

    async def resolve_interaction(self, reference: InteractionRef) -> Interaction:
        """Resolve one exact persisted interaction."""
        ...

    async def latest_poke(
        self, channel_id: int, *, actor: str, target_user: str
    ) -> Interaction | None:
        """Read the latest confirmed poke for one actor and target."""
        ...

    async def relevant_interactions(
        self,
        channel_id: int,
        *,
        messages: tuple[MessageRef, ...],
        participants: tuple[str, ...],
        limit: int = 16,
    ) -> tuple[Interaction, ...]:
        """Read interactions attached to current messages or participants."""
        ...


class MessageWriter(Protocol):
    """Expose durable message and interaction mutations."""

    async def record(self, message: NewMessage) -> Recorded:
        """Commit one deduplicated message and its conversation sequence."""
        ...

    async def recall(self, fact: NewRecall) -> Recall:
        """Commit confirmed deletion evidence."""
        ...

    async def record_interaction(self, fact: NewInteraction) -> Interaction:
        """Commit one platform interaction without consuming message sequence."""
        ...


class MessageStream(Protocol):
    """Expose wake-driven readers over committed message and recall facts."""

    def follow_updates(
        self, channel_id: int, *, after: int = 0, recall_after: int = 0
    ) -> AsyncGenerator[Message | Recall]:
        """Stream committed message and recall facts."""
        ...


class MessageService(
    ChannelDirectory,
    ChannelWriter,
    MessageStatistics,
    MessageReader,
    InteractionReader,
    MessageWriter,
    MessageStream,
    Protocol,
):
    """Expose every messaging capability available to plugins and extensions."""


class AttachmentReader(Protocol):
    """Expose live attachment metadata and owned content reads."""

    async def read(self, identity: str) -> Attachment:
        """Read one named reference and its content metadata."""
        ...

    def open(self, identity: str) -> AttachmentContentContext:
        """Return one owned content context for a reference identity."""
        ...

    async def list(
        self,
        *,
        after: str = "",
        limit: int = 100,
        source: Literal["upload", "cache"] | None = None,
    ) -> AttachmentPage:
        """Read one page of stored attachment references."""
        ...


class AttachmentWriter(Protocol):
    """Expose upload staging and platform media cache acquisition."""

    async def stage(
        self, chunks: AsyncIterable[bytes], name: str, *, image: bool = False
    ) -> Attachment:
        """Publish one bounded upload and return its leased reference."""
        ...

    async def obtain(self, message_id: int, path: tuple[int, ...]) -> Attachment:
        """Resolve and cache one platform media reference."""
        ...


class AttachmentStore(AttachmentReader, AttachmentWriter, Protocol):
    """Expose every attachment capability available to WebChat and plugins."""


class AttachmentStatistics(Protocol):
    """Expose registered physical and logical attachment totals."""

    async def stats(self) -> AttachmentStorage:
        """Read attachment totals without scanning the filesystem."""
        ...
