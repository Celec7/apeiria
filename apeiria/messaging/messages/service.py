"""Persist messages and expose messaging query collaborators behind one facade."""

import asyncio
from collections.abc import AsyncGenerator, Collection
from typing import Literal

from sqlalchemy import func, select

import apeiria.messaging.messages.directory as channels
import apeiria.messaging.messages.history as history  # noqa: PLR0402
import apeiria.messaging.messages.interactions as interactions  # noqa: PLR0402
import apeiria.messaging.messages.media as message_media
import apeiria.messaging.messages.profiles as profiles  # noqa: PLR0402
import apeiria.messaging.messages.queries as queries  # noqa: PLR0402
import apeiria.messaging.messages.recalls as recalls  # noqa: PLR0402
import apeiria.messaging.messages.replies as replies  # noqa: PLR0402
import apeiria.messaging.messages.updates as updates  # noqa: PLR0402
from apeiria.db import DbWriteGate
from apeiria.db.models import MessageAttachmentRow, MessageRow
from apeiria.messaging.attachments.types import MediaSource
from apeiria.messaging.messages._record import record as record_fact
from apeiria.messaging.messages.members import (
    MemberReader,
    MemberSnapshots,
    uninfo_members,
)
from apeiria.messaging.subjects import Subjects
from apeiria.messaging.types import (
    AttachmentError,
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

__all__ = ["Messages"]


class Messages:
    """Own message transactions and coalesced hints for persistent history readers."""

    def __init__(
        self, gate: DbWriteGate, *, member_reader: MemberReader | None = None
    ) -> None:
        """Bind the write gate and the optional native member enumerator."""
        self._gate = gate
        self._listeners: set[asyncio.Event] = set()
        self._members = MemberSnapshots(
            member_reader if member_reader is not None else uninfo_members
        )

    async def ensure_channel(self, key: ChannelKey) -> Channel:
        """Create a conversation if absent and return its detached identity."""
        return await channels.ensure_channel(self._gate, key)

    async def storage(self) -> HistoryStorage:
        """Count uncleared content as database data without duplicating file totals."""
        return await queries.storage(self._gate)

    async def get_channel(self, channel_id: int) -> Channel | None:
        """Read a conversation without creating it."""
        return await channels.get_channel(self._gate, channel_id)

    async def members(
        self, channel: Channel, *, fresh: bool = False
    ) -> MemberDirectory:
        """Read the current group's bounded member snapshot."""
        return await self._members.get(channel, fresh=fresh)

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
        """Read a bounded page of conversations in stable identity order."""
        return await channels.channels(
            self._gate,
            platform,
            bot=bot,
            kind=kind,
            target=target,
            parent=parent,
            after=after,
            limit=limit,
        )

    async def channel_profile(self, channel_id: int) -> ChannelProfile | None:
        """Read one conversation's mutable presentation profile."""
        return await profiles.channel_profile(self._gate, channel_id)

    async def channel_profiles(
        self, channel_ids: tuple[int, ...]
    ) -> dict[int, ChannelProfile]:
        """Read requested conversation profiles in one query."""
        return await profiles.channel_profiles(self._gate, channel_ids)

    async def identity_profile(
        self, platform: str, bot: str, user: str
    ) -> IdentityProfile | None:
        """Read one user's current presentation profile."""
        return await profiles.identity_profile(self._gate, platform, bot, user)

    async def identity_profiles(
        self, values: tuple[tuple[str, str, str], ...]
    ) -> dict[tuple[str, str, str], IdentityProfile]:
        """Read requested user presentation profiles in one bounded query."""
        return await profiles.identity_profiles(self._gate, values)

    async def save_channel_profile(self, value: ChannelProfile) -> None:
        """Replace one conversation's presentation profile."""
        await profiles.save_channel_profile(self._gate, value)

    async def save_identity_profile(self, value: IdentityProfile) -> None:
        """Replace one user's presentation profile."""
        await profiles.save_identity_profile(self._gate, value)

    async def subjects(
        self,
        query: str = "",
        *,
        kind: Literal["user", "channel"],
        platform: str | None = None,
        bot: str | None = None,
        limit: int = 50,
    ) -> Subjects:
        """Search finite local identity candidates without creating directory state."""
        return await channels.subjects(
            self._gate,
            query,
            kind=kind,
            platform=platform,
            bot=bot,
            limit=limit,
        )

    async def record(self, message: NewMessage) -> Recorded:
        """Commit deduplication, sequence assignment and the message in one transaction.

        Reusing an external identity with different facts is rejected. A repeated
        identical message returns its original identity without consuming a sequence.
        """
        try:
            return await record_fact(self._gate, message)
        finally:
            # Commit cancellation may leave persisted facts; always wake readers.
            updates.notify(self._listeners)

    async def recall(self, fact: NewRecall) -> Recall:
        """Persist confirmed evidence, including facts received before their message."""
        try:
            return await recalls.record_for_gate(self._gate, fact)
        finally:
            updates.notify(self._listeners)

    async def record_interaction(self, fact: NewInteraction) -> Interaction:
        """Persist one platform interaction without consuming message sequence."""
        return await interactions.record_for_gate(self._gate, fact)

    async def interactions(
        self, channel_id: int, *, after: int = 0, limit: int = 100
    ) -> tuple[Interaction, ...]:
        """Read a bounded interaction page using its independent durable cursor."""
        return await interactions.page(self._gate, channel_id, after=after, limit=limit)

    async def resolve_interaction(self, reference: InteractionRef) -> Interaction:
        """Resolve an exact persisted interaction without exposing its ORM row."""
        return await interactions.resolve(self._gate, reference)

    async def latest_poke(
        self, channel_id: int, *, actor: str, target_user: str
    ) -> Interaction | None:
        """Read the latest confirmed poke by one actor to one user in a channel."""
        return await interactions.latest_poke(
            self._gate, channel_id, actor=actor, target_user=target_user
        )

    async def relevant_interactions(
        self,
        channel_id: int,
        *,
        messages: tuple[MessageRef, ...],
        participants: tuple[str, ...],
        limit: int = 16,
    ) -> tuple[Interaction, ...]:
        """Select bounded interactions attached to current messages or speakers."""
        return await interactions.relevant(
            self._gate,
            channel_id,
            messages=messages,
            participants=participants,
            limit=limit,
        )

    async def locate(
        self, platform: str, bot: str, external_id: str, *, target: str | None = None
    ) -> tuple[ChannelKey, ...]:
        """Read known scopes for a protocol-addressed message without guessing one."""
        return await queries.locate(
            self._gate, platform, bot, external_id, target=target
        )

    async def recalls(
        self, channel_id: int, *, after: int = 0, limit: int = 100
    ) -> tuple[Recall, ...]:
        """Read a bounded page using deletion evidence's own durable cursor."""
        return await recalls.page(self._gate, channel_id, after=after, limit=limit)

    async def observations(self, message_id: int) -> tuple[Observation, ...]:
        """Read raw observations explicitly without including them in history or SSE."""
        return await queries.observations(self._gate, message_id)

    async def resolve(self, reference: MessageRef) -> Message:
        """Read a current persisted value after checking its complete identity."""
        return await queries.resolve(self._gate, reference)

    async def inspect(self, reference: MessageRef) -> Message:
        """Read an exact persisted reference with its current recall/cleanup flags."""
        return await queries.inspect(self._gate, reference)

    async def get(self, message_id: int) -> Message | None:
        """Read one persisted message and its stable conversation identity."""
        return await queries.get(self._gate, message_id)

    async def latest_reference_times(self, ref_ids: Collection[str]) -> dict[str, int]:
        """Return the latest non-cleared message time for each referenced attachment."""
        if not ref_ids:
            return {}
        async with self._gate.read() as session:
            rows = (
                await session.execute(
                    select(
                        MessageAttachmentRow.ref_id,
                        func.max(MessageRow.created_at_ms),
                    )
                    .join(
                        MessageRow,
                        MessageRow.id == MessageAttachmentRow.message_id,
                    )
                    .where(
                        MessageRow.cleared.is_(False),
                        MessageAttachmentRow.ref_id.in_(ref_ids),
                    )
                    .group_by(MessageAttachmentRow.ref_id)
                )
            ).all()
            return {str(ref_id): int(timestamp) for ref_id, timestamp in rows}

    async def live_message_ids(self, message_ids: Collection[int]) -> frozenset[int]:
        """Return existing messages that are not cleared."""
        if not message_ids:
            return frozenset()
        async with self._gate.read() as session:
            rows = await session.scalars(
                select(MessageRow.id).where(
                    MessageRow.id.in_(message_ids),
                    MessageRow.cleared.is_(False),
                )
            )
            return frozenset(rows)

    async def media_source(self, message_id: int, path: tuple[int, ...]) -> MediaSource:
        """Resolve one platform media segment for on-demand attachment caching."""
        message = await self.get(message_id)
        if message is None or message.cleared:
            reason = "消息历史已清理，不能再获取其中的附件引用"
            raise AttachmentError(reason)
        return await message_media.media_source(message, path)

    async def quoted(self, reference: MessageRef) -> Message | None:
        """Resolve one explicit same-conversation quote without guessing identity."""
        return await replies.quoted(self._gate, reference)

    async def reply_chain(
        self, reference: MessageRef, *, max_depth: int = 3
    ) -> ReplyChain:
        """Trace explicit reply ancestors with bounded, honest unavailable nodes."""
        return await replies.reply_chain(self._gate, reference, max_depth=max_depth)

    async def reply_thread(
        self, reference: MessageRef, *, limit: int = 32
    ) -> ReplyThread:
        """Resolve a bounded tree of explicit same-conversation reply links."""
        return await replies.reply_thread(self._gate, reference, limit=limit)

    async def lookup(
        self, channel_id: int, ids: tuple[int, ...]
    ) -> tuple[Message, ...]:
        """Read a bounded set of message identities within one conversation."""
        return await queries.lookup(self._gate, channel_id, ids)

    async def find(
        self, channel: ChannelKey, *, direction: Literal["in", "out"], external_id: str
    ) -> Message | None:
        """Find an external message identity without creating a conversation."""
        return await queries.find(
            self._gate, channel, direction=direction, external_id=external_id
        )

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
        """Read chronological history, optionally continuing after a global cursor."""
        return await history.history(
            self._gate,
            channel_id,
            after=after,
            before=before,
            limit=limit,
            query=query,
            origin_ref=origin_ref,
        )

    async def responses(
        self,
        references: tuple[MessageRef, ...],
        *,
        after: int = 0,
        limit: int = 100,
    ) -> tuple[Message, ...]:
        """Read confirmed same-channel output linked to exact valid sources."""
        return await history.responses(self._gate, references, after=after, limit=limit)

    async def cursor(self) -> int:
        """Return the largest committed global message identity, or zero."""
        return await queries.cursor(self._gate)

    async def recall_cursor(self) -> int:
        """Return the current evidence cursor independently of message identities."""
        return await queries.recall_cursor(self._gate)

    async def follow_updates(
        self, channel_id: int, *, after: int = 0, recall_after: int = 0
    ) -> AsyncGenerator[Message | Recall]:
        """Order message pages before recall pages without merging their identities."""
        values = updates.follow_updates(
            self._listeners,
            self.history,
            self.recalls,
            channel_id,
            after=after,
            recall_after=recall_after,
        )
        try:
            async for value in values:
                yield value
        finally:
            await values.aclose()
