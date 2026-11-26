"""Maintain versioned lexical projections and exact in-pool memory embeddings."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sqlalchemy import and_, delete, func, select

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    MemoryIndexStateRow,
    MemoryItemRow,
    MemoryVectorRow,
)
from apeiria.models import EmbeddingRequest, ModelRef
from apeiria.text.tokenizer import Tokenizer

from . import text
from .types import MemoryEmbedding

if TYPE_CHECKING:
    from apeiria.models.ports import ModelEmbedder

MAX_EMBEDDING_TEXT_CHARS = 8192
MAX_INDEX_BATCH = 32


@dataclass(frozen=True, slots=True)
class EmbeddingProfile:
    """Identify one local embedding space and its index-wide dimensions."""

    model: str
    version: str
    dimensions: int


class MemoryIndex:
    """Maintain versioned lexical projections and exact in-pool embeddings."""

    def __init__(
        self,
        gate: DbWriteGate,
        tokenizer: Tokenizer,
        models: ModelEmbedder | None = None,
    ) -> None:
        """Bind storage, lexical projection and the optional local embedding owner."""
        self._gate = gate
        self._tokenizer = tokenizer
        self._models = models
        self._profile: EmbeddingProfile | None = None
        self._checked = False

    async def profile(self) -> EmbeddingProfile | None:
        """Return the current local embedding profile or report unavailability."""
        models = self._models
        model = models.embedding_model if models is not None else None
        if model is None or models is None:
            return None
        if self._checked and self._profile is not None and self._profile.model == model:
            return self._profile
        if self._checked and self._profile is not None:
            self._checked = False
        if self._checked:
            return None
        self._checked = True
        try:
            prepared = await models.prepare_embedding()
        except Exception:  # noqa: BLE001 - optional embedding failure degrades.
            self._profile = None
            return None
        self._profile = EmbeddingProfile(
            model=prepared.model,
            version=prepared.engine_version,
            dimensions=prepared.dimensions,
        )
        await self._synchronize_state(self._profile)
        return self._profile

    async def document(self, assertion: str) -> MemoryEmbedding | None:
        """Embed one assertion for immediate write-time storage."""
        profile = await self.profile()
        if profile is None:
            return None
        return await self._embed(profile, assertion, "document")

    async def scores(  # noqa: PLR0911 - explicit degradation exits.
        self, rows: tuple[MemoryItemRow, ...], query: str
    ) -> tuple[dict[str, float], int, bool]:
        """Return exact cosine scores for the visible candidate IDs."""
        if not rows:
            return {}, 0, False
        if not query.strip():
            return {}, 0, False
        profile = await self.profile()
        if profile is None:
            return {}, 0, True
        query_vector = await self._embed(profile, query, "query")
        if query_vector is None:
            return {}, 0, True
        ids = tuple(row.id for row in rows)
        async with self._gate.read() as session:
            vectors = tuple(
                await session.scalars(
                    select(MemoryVectorRow).where(
                        MemoryVectorRow.memory_id.in_(ids),
                        MemoryVectorRow.model_id == profile.model,
                        MemoryVectorRow.dims == profile.dimensions,
                    )
                )
            )
        if not vectors:
            return {}, 0, True
        try:
            import numpy as np
        except ImportError:
            return {}, 0, True
        query_value = np.frombuffer(query_vector.vector, dtype=np.float32)
        query_norm = float(np.linalg.norm(query_value))
        if query_norm == 0:
            return {}, len(vectors), True
        scores: dict[str, float] = {}
        for row in vectors:
            value = np.frombuffer(row.vector, dtype=np.float32)
            norm = float(np.linalg.norm(value))
            if norm == 0 or value.shape != query_value.shape:
                scores[row.memory_id] = 0.0
                continue
            similarity = float(np.dot(query_value, value) / (query_norm * norm))
            scores[row.memory_id] = min(1.0, max(0.0, similarity))
        return scores, len(vectors), False

    async def rebuild(self, *, limit: int = MAX_INDEX_BATCH) -> int:
        """Rebuild stale lexical projections or missing vectors in one clamped page."""
        if limit < 1:
            message = "内存索引重建页大小必须为正"
            raise ValueError(message)
        limit = min(limit, MAX_INDEX_BATCH)
        stale = await self._stale_lexical(limit)
        if stale:
            return stale
        profile = await self.profile()
        if profile is None:
            return 0
        rows = await self._missing_vectors(profile, limit)
        if not rows:
            return 0
        embeddings: list[tuple[str, MemoryEmbedding]] = []
        for row in rows:
            value = await self._embed(profile, row.assertion, "document")
            if value is not None:
                embeddings.append((row.id, value))
        if not embeddings:
            return 0
        async with self._gate.write() as session:
            for identity, value in embeddings:
                existing = await session.get(MemoryVectorRow, identity)
                if existing is None:
                    session.add(
                        MemoryVectorRow(
                            memory_id=identity,
                            model_id=value.model_id,
                            dims=value.dimensions,
                            vector=value.vector,
                        )
                    )
                else:
                    existing.model_id = value.model_id
                    existing.dims = value.dimensions
                    existing.vector = value.vector
        return len(embeddings)

    async def _stale_lexical(self, limit: int) -> int:
        """Recompute one page of projections written under an older rule version."""
        async with self._gate.write() as session:
            rows = tuple(
                await session.scalars(
                    select(MemoryItemRow)
                    .where(MemoryItemRow.lexical_version != text.MEMORY_LEXICAL_VERSION)
                    .order_by(MemoryItemRow.id)
                    .limit(limit)
                )
            )
            for row in rows:
                terms, token_count = text.projection(row.assertion, self._tokenizer)
                row.lexical_terms = text.dump_terms(terms)
                row.token_count = token_count
                row.lexical_version = text.MEMORY_LEXICAL_VERSION
            remaining = int(
                await session.scalar(
                    select(func.count(MemoryItemRow.id)).where(
                        MemoryItemRow.lexical_version != text.MEMORY_LEXICAL_VERSION
                    )
                )
                or 0
            )
            if remaining == 0:
                state = await session.get(MemoryIndexStateRow, "lexical_version")
                value = str(text.MEMORY_LEXICAL_VERSION)
                if state is None:
                    session.add(MemoryIndexStateRow(key="lexical_version", value=value))
                else:
                    state.value = value
        return len(rows)

    async def _missing_vectors(
        self, profile: EmbeddingProfile, limit: int
    ) -> tuple[MemoryItemRow, ...]:
        """Select present items without a vector for the current embedding profile."""
        async with self._gate.read() as session:
            rows = await session.scalars(
                select(MemoryItemRow)
                .outerjoin(
                    MemoryVectorRow,
                    and_(
                        MemoryVectorRow.memory_id == MemoryItemRow.id,
                        MemoryVectorRow.model_id == profile.model,
                        MemoryVectorRow.dims == profile.dimensions,
                    ),
                )
                .where(
                    MemoryItemRow.lifecycle == "present",
                    MemoryVectorRow.memory_id.is_(None),
                )
                .order_by(MemoryItemRow.recorded_at_ms, MemoryItemRow.id)
                .limit(limit)
            )
            return tuple(rows)

    async def _embed(
        self,
        profile: EmbeddingProfile,
        value: str,
        task: Literal["query", "document"],
    ) -> MemoryEmbedding | None:
        """Call the local embedding owner and retain a validated float32 vector."""
        models = self._models
        if models is None:
            return None
        try:
            result = await models.embed(
                EmbeddingRequest(
                    model=ModelRef(supplier="fastembed", model=profile.model),
                    inputs=(value[:MAX_EMBEDDING_TEXT_CHARS],),
                    task=task,
                    caller="apeiria.memory",
                    purpose="memory",
                    dimensions=profile.dimensions,
                    timeout=3600,
                )
            )
        except Exception:  # noqa: BLE001 - vector absence must not block writes.
            return None
        if result.dimensions != profile.dimensions or len(result.vectors) != 1:
            return None
        try:
            import numpy as np
        except ImportError:
            return None
        vector = np.asarray(result.vectors[0], dtype=np.float32)
        if vector.shape != (profile.dimensions,) or not np.isfinite(vector).all():
            return None
        return MemoryEmbedding(
            model_id=profile.model,
            dimensions=profile.dimensions,
            vector=vector.tobytes(),
        )

    async def _synchronize_state(self, profile: EmbeddingProfile) -> None:
        """Clear incompatible vectors and record the current embedding profile."""
        desired = {
            "embedding_model": profile.model,
            "embedding_version": profile.version,
            "dims": str(profile.dimensions),
        }
        async with self._gate.write() as session:
            rows = {
                row.key: row
                for row in await session.scalars(select(MemoryIndexStateRow))
            }
            incompatible = any(
                rows.get(key) is not None and rows[key].value != value
                for key, value in desired.items()
                if key in {"embedding_model", "embedding_version", "dims"}
            )
            if incompatible:
                await session.execute(delete(MemoryVectorRow))
            for key, value in desired.items():
                row = rows.get(key)
                if row is None:
                    session.add(MemoryIndexStateRow(key=key, value=value))
                else:
                    row.value = value
