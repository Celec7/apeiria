"""Expose a rebuildable channel index and source-checked historical search."""

from apeiria.db import DbWriteGate
from apeiria.messaging import MessageRef
from apeiria.models.ports import ModelRetrieval
from apeiria.retrieval.ports import RetrievalMessageFacts
from apeiria.retrieval.search import RetrievalSearch
from apeiria.retrieval.state import IndexState
from apeiria.retrieval.statistics import RetrievalStatistics
from apeiria.retrieval.sync import DEFAULT_BATCH, KeywordIndex
from apeiria.retrieval.types import (
    EmbeddingIndexStatus,
    HistoryAnchors,
    HistorySearch,
    HistoryStatistics,
    IndexProgress,
)
from apeiria.retrieval.vectors import MAX_VECTOR_INDEX_BATCH, VectorIndex
from apeiria.text.tokenizer import Tokenizer


class Retrieval:
    """Build a rebuildable channel index and return only currently valid sources."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: RetrievalMessageFacts,
        tokenizer: Tokenizer | None = None,
        *,
        models: ModelRetrieval | None = None,
    ) -> None:
        """Bind shared owners and compose keyword, vector, search and statistics."""
        self._gate = gate
        self._messages = messages
        self._tokenizer = tokenizer or Tokenizer()
        self._models = models
        self._vectors = VectorIndex(gate, messages, models, self._state)
        self._indexer = KeywordIndex(gate, messages, self._tokenizer, self._vectors)
        self._search = RetrievalSearch(
            gate,
            messages,
            self._tokenizer,
            models,
            self._indexer.state,
            self._vectors,
        )
        self._statistics = RetrievalStatistics(
            gate, messages, self._tokenizer, self._indexer.state
        )

    async def _state(self, channel_id: int) -> IndexState | None:
        """Preserve the detached state reader used by composed read paths."""
        return await self._indexer.state(channel_id)

    async def sync(
        self, channel_id: int, *, limit: int = DEFAULT_BATCH
    ) -> IndexProgress:
        """Index one recent, forward, backfill, recall and reconciliation page."""
        return await self._indexer.sync(channel_id, limit=limit)

    async def embedding_index_status(self, channel_id: int) -> EmbeddingIndexStatus:
        """Read keyword coverage and current-model vector readiness for a channel."""
        return await self._vectors.embedding_index_status(channel_id)

    async def index_embeddings(
        self, channel_id: int, *, limit: int = MAX_VECTOR_INDEX_BATCH
    ) -> int:
        """Embed one explicit page of indexed sources without holding a DB write."""
        return await self._vectors.index_embeddings(channel_id, limit=limit)

    async def search(
        self,
        channel_id: int,
        query: str,
        *,
        limit: int = 5,
        sender: str | None = None,
        semantic: bool = True,
        deadline: float | None = None,
    ) -> HistorySearch:
        """Return bounded BM25-ranked excerpts scoped before candidate selection."""
        return await self._search.search(
            channel_id,
            query,
            limit=limit,
            sender=sender,
            semantic=semantic,
            deadline=deadline,
        )

    async def statistics(
        self,
        channel_id: int,
        query: str | None,
        *,
        inputs: tuple[MessageRef, ...],
    ) -> HistoryStatistics:
        """Measure prior channel terms before the active human batch contributes."""
        return await self._statistics.statistics(channel_id, query, inputs=inputs)

    async def anchors(
        self,
        channel_id: int,
        inputs: tuple[MessageRef, ...],
        *,
        bucket_days: int = 7,
        bucket_count: int = 4,
    ) -> HistoryAnchors:
        """Classify current human terms against fixed historical calendar buckets."""
        return await self._statistics.anchors(
            channel_id,
            inputs,
            bucket_days=bucket_days,
            bucket_count=bucket_count,
        )
