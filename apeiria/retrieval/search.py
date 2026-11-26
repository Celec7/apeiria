"""Search indexed history and rank bounded candidates without writing the index."""

import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import func, select

from apeiria.db import DbWriteGate
from apeiria.db.models import RetrievalDocumentRow, RetrievalTermRow
from apeiria.messaging import (
    MAX_CURSOR,
    Message,
    MessageError,
    MessageRef,
)
from apeiria.models import ModelError
from apeiria.models.ports import ModelReranker
from apeiria.retrieval import ranking
from apeiria.retrieval.ports import RetrievalMessageFacts
from apeiria.retrieval.state import IndexState
from apeiria.retrieval.types import HistoryHit, HistorySearch
from apeiria.retrieval.vectors import MAX_VECTOR_CANDIDATES, VectorIndex
from apeiria.text.tokenizer import Tokenizer

MAX_QUERY_TERMS = 16
MAX_QUERY_LENGTH = 512
MAX_SEARCH_RESULTS = 10
MAX_TERM_LENGTH = 256
MAX_POSITIONS_PER_TERM = 64
MAX_POSTINGS_PER_TERM = 2000
MAX_CANDIDATES = 4096
MAX_RERANK_CANDIDATES = 40
MAX_TOPOLOGY_SLICE = 32
MAX_PHRASE_CANDIDATES = 20


@dataclass(frozen=True, slots=True)
class _SemanticFallback:
    """Carry a lexical-empty search into the shared semantic ranking path."""

    channel_id: int
    query: str
    limit: int
    sender: str | None
    semantic: bool
    deadline: float | None
    phrase_hits: tuple[HistoryHit, ...]
    terms: tuple[str, ...]
    progress: IndexState | None
    postings_truncated: bool = False
    query_truncated: bool = False


class RetrievalSearch:
    """Return source-checked keyword, semantic and phrase search results."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: RetrievalMessageFacts,
        tokenizer: Tokenizer,
        models: ModelReranker | None,
        state: Callable[[int], Awaitable[IndexState | None]],
        vectors: VectorIndex,
    ) -> None:
        """Bind read access, tokenizer, Models and index collaborators."""
        self._gate = gate
        self._messages = messages
        self._tokenizer = tokenizer
        self._models = models
        self._state = state
        self._vectors = vectors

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
        if (
            not 1 <= channel_id <= MAX_CURSOR
            or not 1 <= limit <= MAX_SEARCH_RESULTS
            or not 1 <= len(query) <= MAX_QUERY_LENGTH
            or (sender is not None and not 1 <= len(sender) <= MAX_QUERY_LENGTH)
        ):
            raise ValueError("历史搜索范围无效")
        phrase_hits = await self._exact_phrase_hits(channel_id, query, limit, sender)
        tokens = self._tokenizer.tokenize(query)
        all_terms = tuple(dict.fromkeys(token.term for token in tokens))
        query_truncated = len(all_terms) > MAX_QUERY_TERMS
        terms = all_terms[:MAX_QUERY_TERMS]
        progress = await self._state(channel_id)
        if not terms:
            return await self._semantic_only(
                _SemanticFallback(
                    channel_id=channel_id,
                    query=query,
                    limit=limit,
                    sender=sender,
                    semantic=semantic,
                    deadline=deadline,
                    phrase_hits=phrase_hits,
                    terms=(),
                    progress=progress,
                    query_truncated=query_truncated,
                )
            )
        (
            docs,
            term_data,
            frequencies,
            document_frequency,
            corpus_count,
            average_length,
            truncated,
        ) = await self._candidate_data(channel_id, terms, sender)
        if not docs:
            return await self._semantic_only(
                _SemanticFallback(
                    channel_id=channel_id,
                    query=query,
                    limit=limit,
                    sender=sender,
                    semantic=semantic,
                    deadline=deadline,
                    phrase_hits=phrase_hits,
                    terms=terms,
                    progress=progress,
                    postings_truncated=truncated,
                    query_truncated=query_truncated,
                )
            )
        scores = ranking.bm25(
            docs,
            frequencies,
            document_frequency,
            corpus_count,
            average_length,
        )
        ranked = sorted(scores, key=lambda identity: (-scores[identity], identity))
        hits: list[HistoryHit] = list(phrase_hits)
        exact_ids = {hit.reference.id for hit in phrase_hits}
        lexical_limit = min(MAX_VECTOR_CANDIDATES, limit * 4)
        for identity in ranked:
            if identity in exact_ids:
                continue
            document = docs[identity]
            reference = MessageRef(id=identity, channel_id=channel_id, seq=document.seq)
            try:
                current = await self._messages.resolve(reference)
            except MessageError:
                continue
            if ranking.version(current) != document.source_version:
                continue
            excerpt_text, before, after = ranking.excerpt(
                current.text, term_data[identity]
            )
            hits.append(
                HistoryHit(
                    reference=reference,
                    created_at_ms=current.created_at_ms,
                    sender=current.sender,
                    sender_name=current.sender_name,
                    sender_kind=current.sender_kind,
                    origin_kind=current.origin.kind,
                    score=scores[identity],
                    excerpt=excerpt_text,
                    omitted_before=before,
                    omitted_after=after,
                    index_truncated=document.truncated,
                )
            )
            if len(hits) == lexical_limit:
                break
        semantic_hits, degraded = (
            await self._vectors.semantic_hits(channel_id, query, limit, sender)
            if semantic
            else ((), False)
        )
        phrase_hits = [hit for hit in hits if hit.exact_match]
        lexical_hits = [hit for hit in hits if not hit.exact_match]
        lexical_rank = {
            hit.reference.id: rank for rank, hit in enumerate(lexical_hits, start=1)
        }
        semantic_rank = {
            hit.reference.id: rank for rank, hit in enumerate(semantic_hits, start=1)
        }
        by_id = {hit.reference.id: hit for hit in (*lexical_hits, *semantic_hits)}
        fused = sorted(
            by_id.values(),
            key=lambda hit: (
                -ranking.reciprocal_rank_score(
                    hit.reference.id, lexical_rank, semantic_rank
                ),
                hit.reference.id,
            ),
        )
        hits = phrase_hits + [
            hit.model_copy(
                update={
                    "score": ranking.reciprocal_rank_score(
                        hit.reference.id, lexical_rank, semantic_rank
                    )
                }
            )
            for hit in fused[: max(0, limit - len(phrase_hits))]
        ]
        sliced, rerank_used, rerank_degraded = await self._rank_and_slice(
            tuple(hits), query, limit, deadline
        )
        return HistorySearch(
            hits=sliced,
            terms=terms,
            complete=progress.history_complete if progress else False,
            indexed_through=progress.message_cursor if progress else 0,
            postings_truncated=truncated,
            query_truncated=query_truncated,
            embedding_used=bool(semantic_hits),
            embedding_degraded=degraded,
            rerank_used=rerank_used,
            rerank_degraded=rerank_degraded,
        )

    async def _semantic_only(self, fallback: _SemanticFallback) -> HistorySearch:
        """Rank exact and semantic hits when lexical candidates are unavailable."""
        semantic_hits, degraded = (
            await self._vectors.semantic_hits(
                fallback.channel_id, fallback.query, fallback.limit, fallback.sender
            )
            if fallback.semantic
            else ((), False)
        )
        hits, rerank_used, rerank_degraded = await self._rank_and_slice(
            tuple((*fallback.phrase_hits, *semantic_hits)[: fallback.limit]),
            fallback.query,
            fallback.limit,
            fallback.deadline,
        )
        progress = fallback.progress
        return HistorySearch(
            hits=hits,
            terms=fallback.terms,
            complete=progress.history_complete if progress else False,
            indexed_through=progress.message_cursor if progress else 0,
            postings_truncated=fallback.postings_truncated,
            query_truncated=fallback.query_truncated,
            embedding_used=bool(semantic_hits),
            embedding_degraded=degraded,
            rerank_used=rerank_used,
            rerank_degraded=rerank_degraded,
        )

    async def _rank_and_slice(
        self,
        hits: tuple[HistoryHit, ...],
        query: str,
        limit: int,
        deadline: float | None,
    ) -> tuple[tuple[HistoryHit, ...], bool, bool]:
        """Apply optional ranking and attach bounded conversation context."""
        selected, used, degraded = await self._rerank_hits(hits, query, limit, deadline)
        return await self._topology_slices(selected), used, degraded

    async def _rerank_hits(
        self,
        hits: tuple[HistoryHit, ...],
        query: str,
        limit: int,
        deadline: float | None,
    ) -> tuple[tuple[HistoryHit, ...], bool, bool]:
        """Optionally reorder current candidates within a caller's execution budget."""
        model = getattr(self._models, "rerank_model", None)
        fixed = tuple(hit for hit in hits if hit.exact_match)
        candidates = tuple(hit for hit in hits if not hit.exact_match)
        candidates = candidates[:MAX_RERANK_CANDIDATES]
        if model is None or deadline is None or time.monotonic() >= deadline:
            return hits, False, False
        if not candidates or len(fixed) >= limit:
            return hits, False, False
        sources, source_changed = await self._current_rerank_sources(candidates)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return hits, False, False
        bounded = ranking.bounded_rerank_request(
            model,
            query,
            sources,
            min(limit - len(fixed), len(sources)),
            remaining,
        )
        if bounded is None:
            return fixed, False, source_changed
        request, sources = bounded
        try:
            assert self._models is not None
            result = await self._models.rerank(request)
        except ModelError as exc:
            from nonebot.log import logger

            logger.warning("History rerank degraded: {}", exc.code)
            return hits, False, True
        ranked: list[HistoryHit] = []
        included: set[int] = set()
        for item in result.items:
            hit = sources[item.index][0]
            try:
                current = await self._messages.resolve(hit.reference)
            except MessageError:
                source_changed = True
                continue
            if current.cleared or current.recalled:
                source_changed = True
                continue
            ranked.append(hit)
            included.add(hit.reference.id)
        ranked.extend(hit for hit, _ in sources if hit.reference.id not in included)
        final = (*fixed, *ranked[: max(0, limit - len(fixed))])
        return final, True, source_changed

    async def _current_rerank_sources(
        self, candidates: tuple[HistoryHit, ...]
    ) -> tuple[list[tuple[HistoryHit, Message]], bool]:
        """Resolve current message bodies and exclude recalled or empty sources."""
        sources: list[tuple[HistoryHit, Message]] = []
        changed = False
        for hit in candidates:
            try:
                message = await self._messages.resolve(hit.reference)
            except MessageError:
                changed = True
                continue
            if message.cleared or message.recalled or not message.text.strip():
                changed = True
                continue
            sources.append((hit, message))
        return sources, changed

    async def _topology_slices(
        self, hits: tuple[HistoryHit, ...]
    ) -> tuple[HistoryHit, ...]:
        """Attach bounded reply-tree and ping-pong references to search hits."""
        values: list[HistoryHit] = []
        for hit in hits:
            try:
                anchor = await self._messages.resolve(hit.reference)
            except MessageError:
                values.append(
                    hit.model_copy(
                        update={
                            "slice_refs": (hit.reference,),
                            "slice_complete": False,
                        }
                    )
                )
                continue
            thread = await self._messages.reply_thread(
                hit.reference, limit=MAX_TOPOLOGY_SLICE
            )
            selected = {reference.id: reference for reference in thread.references}
            complete = thread.complete
            if len(selected) < MAX_TOPOLOGY_SLICE:
                before = await self._messages.history(
                    anchor.channel_id,
                    before=anchor.id,
                    limit=ranking.MAX_TOPOLOGY_NEIGHBORS,
                )
                after = await self._messages.history(
                    anchor.channel_id,
                    after=anchor.id,
                    limit=ranking.MAX_TOPOLOGY_NEIGHBORS,
                )
                before_values, before_complete = ranking.topology_side(
                    anchor, tuple(reversed(before))
                )
                after_values, after_complete = ranking.topology_side(anchor, after)
                complete &= before_complete and after_complete
                for message in (*before_values, *after_values):
                    if len(selected) >= MAX_TOPOLOGY_SLICE:
                        complete = False
                        break
                    selected.setdefault(message.id, message.ref)
            ordered = tuple(sorted(selected.values(), key=lambda ref: ref.seq))
            values.append(
                hit.model_copy(
                    update={"slice_refs": ordered, "slice_complete": complete}
                )
            )
        return tuple(values)

    async def _exact_phrase_hits(
        self, channel_id: int, query: str, limit: int, sender: str | None
    ) -> tuple[HistoryHit, ...]:
        """Supplement token search with a small current-message literal match page."""
        if sender is not None:
            return ()
        candidates = await self._messages.history(
            channel_id,
            query=query,
            limit=min(MAX_PHRASE_CANDIDATES, limit * 2),
        )
        hits: list[HistoryHit] = []
        for candidate in candidates:
            try:
                current = await self._messages.resolve(candidate.ref)
            except MessageError:
                continue
            start = current.text.find(query)
            if start < 0:
                continue
            excerpt_text, before, after = ranking.excerpt(
                current.text, {"literal": ((start, start + len(query)),)}
            )
            hits.append(
                HistoryHit(
                    reference=current.ref,
                    created_at_ms=current.created_at_ms,
                    sender=current.sender,
                    sender_name=current.sender_name,
                    sender_kind=current.sender_kind,
                    origin_kind=current.origin.kind,
                    score=0,
                    excerpt=excerpt_text,
                    omitted_before=before,
                    omitted_after=after,
                    exact_match=True,
                )
            )
            if len(hits) == limit:
                break
        return tuple(hits)

    async def _candidate_data(
        self, channel_id: int, terms: tuple[str, ...], sender: str | None
    ) -> tuple[
        dict[int, RetrievalDocumentRow],
        dict[int, dict[str, tuple[tuple[int, int], ...]]],
        dict[int, dict[str, int]],
        dict[str, int],
        int,
        float,
        bool,
    ]:
        """Read channel-scoped postings and bounded metadata for BM25 scoring."""
        async with self._gate.read() as session:
            corpus_statement = select(
                func.count(RetrievalDocumentRow.message_id),
                func.coalesce(func.avg(RetrievalDocumentRow.token_count), 0.0),
            ).where(RetrievalDocumentRow.channel_id == channel_id)
            if sender is not None:
                corpus_statement = corpus_statement.where(
                    RetrievalDocumentRow.sender == sender
                )
            corpus_count, average_length = (
                await session.execute(corpus_statement)
            ).one()
            corpus_count = int(corpus_count)
            average_length = float(average_length)
            document_frequency: dict[str, int] = {}
            for term in terms:
                frequency_statement = (
                    select(func.count(RetrievalTermRow.message_id))
                    .join(
                        RetrievalDocumentRow,
                        RetrievalDocumentRow.message_id == RetrievalTermRow.message_id,
                    )
                    .where(
                        RetrievalTermRow.channel_id == channel_id,
                        RetrievalTermRow.term == term,
                    )
                )
                if sender is not None:
                    frequency_statement = frequency_statement.where(
                        RetrievalDocumentRow.sender == sender
                    )
                document_frequency[term] = int(
                    await session.scalar(frequency_statement) or 0
                )
            by_id: dict[int, RetrievalDocumentRow] = {}
            postings: dict[int, dict[str, tuple[tuple[int, int], ...]]] = defaultdict(
                dict
            )
            frequencies: dict[int, dict[str, int]] = defaultdict(dict)
            truncated = False
            for term in terms:
                posting_statement = (
                    select(RetrievalTermRow, RetrievalDocumentRow)
                    .join(
                        RetrievalDocumentRow,
                        RetrievalDocumentRow.message_id == RetrievalTermRow.message_id,
                    )
                    .where(
                        RetrievalTermRow.channel_id == channel_id,
                        RetrievalTermRow.term == term,
                    )
                    .order_by(RetrievalTermRow.message_id.desc())
                    .limit(MAX_POSTINGS_PER_TERM + 1)
                )
                if sender is not None:
                    posting_statement = posting_statement.where(
                        RetrievalDocumentRow.sender == sender
                    )
                rows = tuple(await session.execute(posting_statement))
                if len(rows) > MAX_POSTINGS_PER_TERM:
                    truncated = True
                    rows = rows[:MAX_POSTINGS_PER_TERM]
                for term_row, document in rows:
                    by_id[document.message_id] = document
                    frequencies[document.message_id][term] = term_row.frequency
                    postings[document.message_id][term] = tuple(
                        (int(start), int(end)) for start, end in term_row.positions
                    )
            if len(by_id) > MAX_CANDIDATES:
                truncated = True
                keep = set(sorted(by_id, reverse=True)[:MAX_CANDIDATES])
                by_id = {
                    identity: item
                    for identity, item in by_id.items()
                    if identity in keep
                }
                postings = defaultdict(
                    dict,
                    {
                        identity: value
                        for identity, value in postings.items()
                        if identity in keep
                    },
                )
                frequencies = defaultdict(
                    dict,
                    {
                        identity: value
                        for identity, value in frequencies.items()
                        if identity in keep
                    },
                )
            return (
                by_id,
                postings,
                frequencies,
                document_frequency,
                corpus_count,
                average_length,
                truncated,
            )
