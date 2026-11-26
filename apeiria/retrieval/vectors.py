"""Own optional vector index state and semantic candidate retrieval."""

from collections.abc import Awaitable, Callable

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from apeiria.db import DbWriteGate
from apeiria.db.models import RetrievalDocumentRow
from apeiria.messaging import MAX_CURSOR, Message, MessageError
from apeiria.models import (
    EmbeddingRequest,
    EmbeddingResult,
    ModelError,
    ModelRef,
)
from apeiria.models.ports import ModelEmbedder
from apeiria.retrieval.ports import RetrievalMessageFacts
from apeiria.retrieval.ranking import excerpt, version
from apeiria.retrieval.state import IndexState
from apeiria.retrieval.types import EmbeddingIndexStatus, HistoryHit

MAX_VECTOR_INDEX_BATCH = 32
MAX_VECTOR_CANDIDATES = 40
MAX_VECTOR_TEXT_CHARS = 8192
VECTOR_DIMENSIONS = 1024


class VectorIndex:
    """Maintain the optional sqlite-vec store and produce semantic candidates."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: RetrievalMessageFacts,
        models: ModelEmbedder | None,
        state: Callable[[int], Awaitable[IndexState | None]],
    ) -> None:
        """Bind storage, Messaging, Models and the detached keyword state reader."""
        self._gate = gate
        self._messages = messages
        self._models = models
        self._state = state
        self._vector_table_ready = False

    @property
    def table_ready(self) -> bool:
        """Report whether this process has created the optional vector table."""
        return self._vector_table_ready

    async def embedding_index_status(self, channel_id: int) -> EmbeddingIndexStatus:
        """Read keyword coverage and current-model vector readiness for a channel."""
        if not 1 <= channel_id <= MAX_CURSOR:
            raise MessageError
        model = self._models.embedding_model if self._models is not None else None
        progress = await self._state(channel_id)
        async with self._gate.read() as session:
            source_count = int(
                await session.scalar(
                    select(func.count(RetrievalDocumentRow.message_id)).where(
                        RetrievalDocumentRow.channel_id == channel_id
                    )
                )
                or 0
            )
            table_exists = bool(
                await session.scalar(
                    text(
                        "SELECT count(*) FROM sqlite_master "
                        "WHERE type = 'table' AND name = 'retrieval_vectors'"
                    )
                )
            )
            if model is None:
                return EmbeddingIndexStatus(
                    channel_id=channel_id,
                    embedding_enabled=False,
                    model=None,
                    store_ready=table_exists,
                    history_complete=progress.history_complete if progress else False,
                    source_count=source_count,
                )
            if not table_exists:
                return EmbeddingIndexStatus(
                    channel_id=channel_id,
                    embedding_enabled=True,
                    model=model,
                    store_ready=False,
                    history_complete=progress.history_complete if progress else False,
                    source_count=source_count,
                    indexed_count=0,
                    pending_count=source_count,
                )
            try:
                indexed_count = int(
                    await session.scalar(
                        text(
                            "SELECT count(*) FROM retrieval_index_documents AS d "
                            "JOIN retrieval_vectors AS v "
                            "ON v.message_id = d.message_id "
                            "AND v.source_version = d.source_version "
                            "WHERE d.channel_id = :channel AND v.model_id = :model"
                        ),
                        {"channel": channel_id, "model": model},
                    )
                    or 0
                )
            except SQLAlchemyError:
                return EmbeddingIndexStatus(
                    channel_id=channel_id,
                    embedding_enabled=True,
                    model=model,
                    store_ready=False,
                    history_complete=progress.history_complete if progress else False,
                    source_count=source_count,
                )
        return EmbeddingIndexStatus(
            channel_id=channel_id,
            embedding_enabled=True,
            model=model,
            store_ready=True,
            history_complete=progress.history_complete if progress else False,
            source_count=source_count,
            indexed_count=indexed_count,
            pending_count=max(0, source_count - indexed_count),
        )

    async def index_embeddings(
        self, channel_id: int, *, limit: int = MAX_VECTOR_INDEX_BATCH
    ) -> int:
        """Embed one explicit page of indexed sources without holding a DB write."""
        if (
            not 1 <= channel_id <= MAX_CURSOR
            or not 1 <= limit <= MAX_VECTOR_INDEX_BATCH
        ):
            raise ValueError("向量索引批次范围无效")
        model = self._models.embedding_model if self._models is not None else None
        if model is None:
            return 0
        await self._ensure_vector_table()
        rows = await self._unembedded_documents(channel_id, limit, model)
        if not rows:
            return 0
        messages = await self._messages.lookup(
            channel_id, tuple(identity for identity, _ in rows)
        )
        versions = dict(rows)
        current = tuple(
            message
            for message in messages
            if not message.cleared
            and not message.recalled
            and message.text.strip()
            and version(message) == versions[message.id]
        )
        if not current:
            return 0
        result = await self._embed_documents(current, model)
        if result is None:
            return 0
        return await self._store_embeddings(channel_id, current, model, result)

    async def _embed_documents(
        self, messages: tuple[Message, ...], model: str
    ) -> EmbeddingResult | None:
        """Calculate one bounded document batch through the Models owner."""
        assert self._models is not None
        result = await self._models.embed(
            EmbeddingRequest(
                model=ModelRef(supplier="fastembed", model=model),
                inputs=tuple(
                    message.text[:MAX_VECTOR_TEXT_CHARS] for message in messages
                ),
                task="document",
                caller="retrieval",
                purpose="index",
                timeout=3600,
            )
        )
        if (
            result.dimensions != VECTOR_DIMENSIONS
            or len(result.vectors) != len(messages)
            or self._models.embedding_model != model
        ):
            return None
        return result

    async def _store_embeddings(
        self,
        channel_id: int,
        messages: tuple[Message, ...],
        model: str,
        result: EmbeddingResult,
    ) -> int:
        """Revalidate current Messaging facts, then atomically replace their vectors."""
        import sqlite_vec

        async with self._gate.write() as session:
            saved = 0
            for message, vector in zip(messages, result.vectors, strict=True):
                try:
                    latest = await self._messages.resolve(message.ref)
                except MessageError:
                    continue
                if version(latest) != version(message):
                    continue
                await session.execute(
                    text("DELETE FROM retrieval_vectors WHERE message_id = :id"),
                    {"id": message.id},
                )
                await session.execute(
                    text(
                        "INSERT INTO retrieval_vectors "
                        "(message_id, channel_id, model_id, sender, space_id, "
                        "source_version, embedding) "
                        "VALUES (:id, :channel, :model, :sender, :space, "
                        ":version, :embedding)"
                    ),
                    {
                        "id": message.id,
                        "channel": channel_id,
                        "model": model,
                        "sender": message.sender,
                        "space": result.space_id,
                        "version": version(message),
                        "embedding": sqlite_vec.serialize_float32(list(vector)),
                    },
                )
                saved += 1
            return saved

    async def _ensure_vector_table(self) -> None:
        """Create the optional sqlite-vec store on a connection with the extension."""
        if self._vector_table_ready:
            return
        async with self._gate.write() as session:
            await session.execute(
                text(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS retrieval_vectors USING vec0("
                    "message_id INTEGER PRIMARY KEY, "
                    "channel_id INTEGER PARTITION KEY, "
                    "model_id TEXT, sender TEXT, space_id TEXT, source_version TEXT, "
                    f"embedding float[{VECTOR_DIMENSIONS}] distance_metric=cosine)"
                )
            )
        self._vector_table_ready = True

    async def _unembedded_documents(
        self, channel_id: int, limit: int, model: str
    ) -> tuple[tuple[int, str], ...]:
        """Select old-enough keyword documents whose vectors are not current."""
        async with self._gate.read() as session:
            rows = await session.execute(
                text(
                    "SELECT d.message_id, d.source_version "
                    "FROM retrieval_index_documents AS d "
                    "LEFT JOIN retrieval_vectors AS v ON v.message_id = d.message_id "
                    "WHERE d.channel_id = :channel "
                    "AND (v.message_id IS NULL OR v.model_id != :model) "
                    "ORDER BY d.message_id DESC LIMIT :limit"
                ),
                {"channel": channel_id, "model": model, "limit": limit},
            )
            return tuple((int(identity), str(version_)) for identity, version_ in rows)

    async def semantic_hits(
        self, channel_id: int, query: str, limit: int, sender: str | None
    ) -> tuple[list[HistoryHit], bool]:
        """Append bounded semantic candidates when the optional vector path is ready."""
        model = self._models.embedding_model if self._models is not None else None
        if model is None:
            return [], False
        assert self._models is not None
        try:
            await self._ensure_vector_table()
            if not await self._has_vectors(channel_id, model):
                return [], False
            query_result = await self._models.embed(
                EmbeddingRequest(
                    model=ModelRef(supplier="fastembed", model=model),
                    inputs=(query,),
                    task="query",
                    caller="retrieval",
                    purpose="search",
                )
            )
            if query_result.dimensions != VECTOR_DIMENSIONS:
                return [], True
            candidates, stale_space = await self._vector_candidates(
                channel_id, model, query_result, limit, sender
            )
            if stale_space:
                return [], True
            hits = await self._materialize_vector_hits(channel_id, candidates, limit)
        except ModelError, SQLAlchemyError, OSError, ImportError:
            return [], True
        else:
            return hits, False

    async def _has_vectors(self, channel_id: int, model: str) -> bool:
        """Avoid query inference until this channel has a model's indexed vectors."""
        async with self._gate.read() as session:
            count = await session.scalar(
                text(
                    "SELECT count(*) FROM retrieval_vectors "
                    "WHERE channel_id = :channel AND model_id = :model"
                ),
                {"channel": channel_id, "model": model},
            )
        return bool(count)

    async def _vector_candidates(
        self,
        channel_id: int,
        model: str,
        query: EmbeddingResult,
        limit: int,
        sender: str | None,
    ) -> tuple[tuple[tuple[int, float, str], ...], bool]:
        """Query one scoped encoding space and report vectors from another space."""
        import sqlite_vec

        sender_filter = " AND sender = :sender" if sender is not None else ""
        async with self._gate.read() as session:
            rows = await session.execute(
                text(
                    "SELECT message_id, distance, source_version "
                    "FROM retrieval_vectors "
                    "WHERE embedding MATCH :vector AND k = :limit "
                    "AND channel_id = :channel AND model_id = :model "
                    "AND space_id = :space"
                    f"{sender_filter} ORDER BY distance"
                ),
                {
                    "vector": sqlite_vec.serialize_float32(list(query.vectors[0])),
                    "limit": min(MAX_VECTOR_CANDIDATES, limit * 4),
                    "channel": channel_id,
                    "model": model,
                    "sender": sender,
                    "space": query.space_id,
                },
            )
            candidates = tuple(
                (int(identity), float(distance), str(version_))
                for identity, distance, version_ in rows
            )
            if candidates:
                return candidates, False
            stale_count = await session.scalar(
                text(
                    "SELECT count(*) FROM retrieval_vectors "
                    "WHERE channel_id = :channel AND model_id = :model "
                    "AND space_id != :space"
                ),
                {
                    "channel": channel_id,
                    "model": model,
                    "space": query.space_id,
                },
            )
        return (), bool(stale_count)

    async def _materialize_vector_hits(
        self,
        channel_id: int,
        candidates: tuple[tuple[int, float, str], ...],
        limit: int,
    ) -> list[HistoryHit]:
        """Resolve vector identities through Messaging before returning excerpts."""
        current_messages = await self._messages.lookup(
            channel_id, tuple(identity for identity, _, _ in candidates)
        )
        by_id = {message.id: message for message in current_messages}
        hits: list[HistoryHit] = []
        for identity, distance, version_ in candidates:
            current = by_id.get(identity)
            if (
                current is None
                or current.cleared
                or current.recalled
                or version(current) != version_
            ):
                continue
            similarity = max(0.0, min(1.0, 1.0 - distance / 2))
            excerpt_text, before, after = excerpt(current.text, {})
            hits.append(
                HistoryHit(
                    reference=current.ref,
                    created_at_ms=current.created_at_ms,
                    sender=current.sender,
                    sender_name=current.sender_name,
                    sender_kind=current.sender_kind,
                    origin_kind=current.origin.kind,
                    score=similarity,
                    excerpt=excerpt_text,
                    omitted_before=before,
                    omitted_after=after,
                )
            )
            if len(hits) == limit:
                break
        return hits
