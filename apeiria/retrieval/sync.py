"""Advance the keyword index one bounded page at a time."""

import time
from collections import Counter, defaultdict

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    RetrievalDocumentRow,
    RetrievalIndexStateRow,
    RetrievalTermRow,
)
from apeiria.messaging import (
    MAX_CURSOR,
    MAX_PAGE_SIZE,
    Message,
    MessageError,
)
from apeiria.retrieval import ranking
from apeiria.retrieval.ports import RetrievalMessageFacts
from apeiria.retrieval.state import (
    CommitPage,
    IndexChangedError,
    IndexState,
    PreparedDocument,
)
from apeiria.retrieval.types import IndexProgress
from apeiria.retrieval.vectors import VectorIndex
from apeiria.text.tokenizer import Tokenizer

DEFAULT_BATCH = 64
MAX_BATCH = MAX_PAGE_SIZE
MAX_DOCUMENT_TOKENS = 8192
MAX_TERM_LENGTH = 256
MAX_POSITIONS_PER_TERM = 64


class KeywordIndex:
    """Own keyword document commits and durable progress transitions."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: RetrievalMessageFacts,
        tokenizer: Tokenizer,
        vectors: VectorIndex,
    ) -> None:
        """Bind the write gate, Messaging owner, tokenizer and vector cleanup state."""
        self._gate = gate
        self._messages = messages
        self._tokenizer = tokenizer
        self._vectors = vectors

    async def sync(
        self, channel_id: int, *, limit: int = DEFAULT_BATCH
    ) -> IndexProgress:
        """Index one recent, forward, backfill, recall and reconciliation page."""
        if not 1 <= channel_id <= MAX_CURSOR or not 1 <= limit <= MAX_BATCH:
            raise ValueError("检索索引批次范围无效")
        state = await self.state(channel_id)
        page, next_state = await self._message_page(channel_id, state, limit)
        prepared = [self._prepare(message) for message in page]
        recalls, recall_cursor = await self._recall_page(
            channel_id, state.recall_cursor if state else 0, limit
        )
        reconcile_entries, reconcile_cursor = await self._reconcile_page(
            channel_id, state.reconcile_cursor if state else 0, limit
        )
        reconcile_ids = tuple(identity for identity, _ in reconcile_entries)
        expected_versions = dict(reconcile_entries)
        reconciled = await self._messages.lookup(channel_id, reconcile_ids)
        valid_ids = {
            message.id
            for message in reconciled
            if not message.cleared and not message.recalled
        }
        removals = set(reconcile_ids) - valid_ids
        prepared.extend(
            self._prepare(message)
            for message in reconciled
            if message.id in valid_ids
            and ranking.version(message) != expected_versions[message.id]
        )
        removals.update(identity for identity in recalls if identity is not None)
        try:
            indexed = await self._commit_page(
                CommitPage(
                    channel_id=channel_id,
                    expected=state,
                    state=next_state,
                    prepared=tuple(prepared),
                    removals=removals,
                    recall_cursor=recall_cursor,
                    reconcile_cursor=reconcile_cursor,
                )
            )
        except IndexChangedError:
            current = await self.state(channel_id)
            assert current is not None
            return IndexProgress(
                indexed=0,
                removed=0,
                complete=current.history_complete,
                message_cursor=current.message_cursor,
            )
        current = await self.state(channel_id)
        assert current is not None
        return IndexProgress(
            indexed=indexed,
            removed=len(removals),
            complete=current.history_complete,
            message_cursor=current.message_cursor,
        )

    async def state(self, channel_id: int) -> IndexState | None:
        """Read one detached channel progress value."""
        async with self._gate.read() as session:
            row = await session.get(RetrievalIndexStateRow, channel_id)
            return (
                IndexState(
                    message_cursor=row.message_cursor,
                    backfill_before=row.backfill_before,
                    history_complete=row.history_complete,
                    recall_cursor=row.recall_cursor,
                    reconcile_cursor=row.reconcile_cursor,
                )
                if row is not None
                else None
            )

    async def _message_page(
        self, channel_id: int, state: IndexState | None, limit: int
    ) -> tuple[tuple[Message, ...], IndexState]:
        """Prefer new messages, then work backwards from a recent first page."""
        if state is None:
            page = await self._messages.history(channel_id, limit=limit)
            cursor = max(
                (item.id for item in page), default=await self._messages.cursor()
            )
            return page, IndexState(
                message_cursor=cursor,
                backfill_before=min((item.id for item in page), default=0),
                history_complete=len(page) < limit,
                recall_cursor=0,
                reconcile_cursor=0,
            )
        newer = await self._messages.history(
            channel_id, after=state.message_cursor, limit=limit
        )
        if newer:
            return newer, IndexState(
                message_cursor=max(item.id for item in newer),
                backfill_before=state.backfill_before,
                history_complete=state.history_complete,
                recall_cursor=state.recall_cursor,
                reconcile_cursor=state.reconcile_cursor,
            )
        if state.history_complete or not state.backfill_before:
            return (), state
        older = await self._messages.history(
            channel_id, before=state.backfill_before, limit=limit
        )
        return older, IndexState(
            message_cursor=state.message_cursor,
            backfill_before=min((item.id for item in older), default=0),
            history_complete=len(older) < limit,
            recall_cursor=state.recall_cursor,
            reconcile_cursor=state.reconcile_cursor,
        )

    async def _recall_page(
        self, channel_id: int, cursor: int, limit: int
    ) -> tuple[tuple[int, ...], int]:
        """Resolve a bounded recall page to local message identities."""
        facts = await self._messages.recalls(channel_id, after=cursor, limit=limit)
        identities: list[int] = []
        for fact in facts:
            for direction in ("in", "out"):
                message = await self._messages.find(
                    fact.channel, direction=direction, external_id=fact.external_id
                )
                if message is not None:
                    identities.append(message.id)
        return tuple(dict.fromkeys(identities)), max(
            (item.id for item in facts), default=cursor
        )

    async def _reconcile_page(
        self, channel_id: int, cursor: int, limit: int
    ) -> tuple[tuple[tuple[int, str], ...], int]:
        """Validate one stable page of existing source identities through Messaging."""
        async with self._gate.read() as session:
            entries = tuple(
                await session.execute(
                    select(
                        RetrievalDocumentRow.message_id,
                        RetrievalDocumentRow.source_version,
                    )
                    .where(
                        RetrievalDocumentRow.channel_id == channel_id,
                        RetrievalDocumentRow.message_id > cursor,
                    )
                    .order_by(RetrievalDocumentRow.message_id)
                    .limit(limit)
                )
            )
        values = tuple((int(identity), str(version)) for identity, version in entries)
        next_cursor = max((identity for identity, _ in values), default=0)
        return values, next_cursor

    def _prepare(self, message: Message) -> PreparedDocument:
        """Tokenize a detached source before entering the serialized write gate."""
        all_tokens = self._tokenizer.tokenize(message.text)
        tokens = all_tokens[:MAX_DOCUMENT_TOKENS]
        positions: dict[str, list[tuple[int, int]]] = defaultdict(list)
        frequencies: Counter[str] = Counter()
        for token in tokens:
            if len(token.term) <= MAX_TERM_LENGTH:
                frequencies[token.term] += 1
                values = positions[token.term]
                if len(values) < MAX_POSITIONS_PER_TERM:
                    values.append((token.start, token.end))
        return PreparedDocument(
            message=message,
            version=ranking.version(message),
            tokens=tokens,
            positions={term: tuple(values) for term, values in positions.items()},
            frequencies=dict(frequencies),
            truncated=len(all_tokens) > MAX_DOCUMENT_TOKENS,
        )

    async def _commit_page(self, page: CommitPage) -> int:
        """Commit documents, contributions and all progress in one write unit."""
        async with self._gate.write() as session:
            row = await session.get(RetrievalIndexStateRow, page.channel_id)
            current = (
                IndexState(
                    message_cursor=row.message_cursor,
                    backfill_before=row.backfill_before,
                    history_complete=row.history_complete,
                    recall_cursor=row.recall_cursor,
                    reconcile_cursor=row.reconcile_cursor,
                )
                if row is not None
                else None
            )
            if current != page.expected:
                raise IndexChangedError("检索索引进度已由并发批次推进")
            current_items: list[PreparedDocument] = []
            for item in page.prepared:
                if not await self._source_is_indexable(item):
                    page.removals.add(item.message.id)
                    continue
                current_items.append(item)
            for item in current_items:
                if self._vectors.table_ready:
                    await session.execute(
                        text("DELETE FROM retrieval_vectors WHERE message_id = :id"),
                        {"id": item.message.id},
                    )
                await self._replace(session, item)
            for identity in page.removals:
                if self._vectors.table_ready:
                    await session.execute(
                        text("DELETE FROM retrieval_vectors WHERE message_id = :id"),
                        {"id": identity},
                    )
                await self._delete_document(session, identity)
            if row is None:
                row = RetrievalIndexStateRow(channel_id=page.channel_id)
                session.add(row)
            row.message_cursor = page.state.message_cursor
            row.backfill_before = page.state.backfill_before
            row.history_complete = page.state.history_complete
            row.recall_cursor = page.recall_cursor
            row.reconcile_cursor = page.reconcile_cursor
            row.updated_at_ms = time.time_ns() // 1_000_000
            return len(current_items)

    async def _source_is_indexable(self, item: PreparedDocument) -> bool:
        """Revalidate a Messaging source and reject empty or changed text."""
        try:
            current = await self._messages.resolve(item.message.ref)
        except MessageError:
            return False
        if ranking.version(current) != item.version:
            raise IndexChangedError("消息内容在分词期间已改变")
        return bool(current.text.strip())

    async def _replace(self, session: AsyncSession, item: PreparedDocument) -> None:
        """Replace one source's token contributions while preserving original text."""
        await session.execute(
            delete(RetrievalTermRow).where(
                RetrievalTermRow.message_id == item.message.id
            )
        )
        await session.merge(
            RetrievalDocumentRow(
                message_id=item.message.id,
                channel_id=item.message.channel_id,
                seq=item.message.seq,
                created_at_ms=item.message.created_at_ms,
                sender=item.message.sender,
                sender_kind=item.message.sender_kind,
                origin_kind=item.message.origin.kind,
                source_version=item.version,
                token_count=len(item.tokens),
                truncated=item.truncated,
            )
        )
        session.add_all(
            RetrievalTermRow(
                channel_id=item.message.channel_id,
                term=term,
                message_id=item.message.id,
                frequency=item.frequencies[term],
                positions=[[start, end] for start, end in positions],
            )
            for term, positions in item.positions.items()
        )

    @staticmethod
    async def _delete_document(session: AsyncSession, identity: int) -> None:
        """Remove term contributions before deleting one derived document row."""
        await session.execute(
            delete(RetrievalTermRow).where(RetrievalTermRow.message_id == identity)
        )
        await session.execute(
            delete(RetrievalDocumentRow).where(
                RetrievalDocumentRow.message_id == identity
            )
        )
