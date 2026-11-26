"""Select visible memory evidence by hard filters, bounded BM25 and semantics."""

import json
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cmp_to_key

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from apeiria.db import DbWriteGate
from apeiria.db.models import MemoryEvidenceRow, MemoryItemRow
from apeiria.messaging import MessageRef
from apeiria.text.tokenizer import Tokenizer

from . import text
from .access import AccessContext, MemoryAccess
from .index import MemoryIndex
from .records import project
from .types import (
    MemoryCoverage,
    MemoryDegradation,
    MemoryGroup,
    MemoryInputError,
    MemoryItem,
    MemoryPack,
    MemoryStatus,
    MemorySubject,
)

MAX_CANDIDATE_ITEMS = 2000
HEAD_PER_PATH = 12
MAX_PACK_ITEMS = 24
ANCHOR_TIE_EPSILON = 0.02
BM25_K1 = 1.2
BM25_B = 0.75
DEFAULT_PACK_TOKEN_BUDGET = 1200
ITEM_TOKEN_OVERHEAD = 8
MAX_QUERY_SOURCE_CHARS = 512


@dataclass(frozen=True, slots=True)
class _Ranked:
    """Retain one scored row and its path-specific evidence."""

    row: MemoryItemRow
    lexical: float
    semantic: float
    anchor: bool

    @property
    def score(self) -> float:
        """Combine complementary paths by their maximum, never by addition."""
        return max(self.lexical, self.semantic)


@dataclass(frozen=True, slots=True)
class _Filters:
    """Carry the exact hard-filter predicates and visible-domain counts."""

    clauses: tuple[ColumnElement[bool], ...]
    visible_total: int
    visible_subjects: int


class MemoryRecall:
    """Select current-scope memories without exposing storage resources."""

    def __init__(
        self,
        gate: DbWriteGate,
        access: MemoryAccess,
        tokenizer: Tokenizer,
        index: MemoryIndex,
    ) -> None:
        """Bind storage, source authority, lexical work and the derived index."""
        self._gate = gate
        self._access = access
        self._tokenizer = tokenizer
        self._index = index

    async def search(
        self,
        query: str,
        *,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...] = (),
        channel_id: int,
        include_historical: bool = False,
        include_archived: bool = False,
        limit: int = 20,
        budget_tokens: int | None = None,
    ) -> MemoryPack:
        """Return one bounded pack for an explicit lexical or semantic query."""
        context = await self._access.context(
            inputs, background, channel_id, now_ms=text.now_ms()
        )
        return await self._pack(
            context,
            query=query,
            include_historical=include_historical,
            include_archived=include_archived,
            limit=limit,
            budget_tokens=budget_tokens,
            automatic=False,
        )

    async def automatic(
        self,
        *,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...] = (),
        channel_id: int,
        limit: int = MAX_PACK_ITEMS,
        budget_tokens: int | None = DEFAULT_PACK_TOKEN_BUDGET,
    ) -> MemoryPack:
        """Return current time-valid memories using the current Run text as query."""
        context = await self._access.context(
            inputs, background, channel_id, now_ms=text.now_ms()
        )
        query = " ".join(
            source.message.text[:MAX_QUERY_SOURCE_CHARS]
            for source in context.sources
            if source.message.text.strip()
        )
        return await self._pack(
            context,
            query=query,
            include_historical=False,
            include_archived=False,
            limit=limit,
            budget_tokens=budget_tokens,
            automatic=True,
        )

    async def _pack(
        self,
        context: AccessContext,
        *,
        query: str,
        include_historical: bool,
        include_archived: bool,
        limit: int,
        budget_tokens: int | None,
        automatic: bool,
    ) -> MemoryPack:
        """Run hard filters, score the narrowed pool and package selected items."""
        if not 1 <= limit <= MAX_PACK_ITEMS:
            message = "记忆包数量超出范围"
            raise MemoryInputError(message)
        async with self._gate.read() as session:
            filters = await self._filters(
                session,
                context,
                include_historical=include_historical,
                include_archived=include_archived,
                time_valid=automatic,
            )
            rows = await self._candidates(session, context, filters)
        terms = text.query_terms(query, self._tokenizer)
        lexical = _lexical_scores(rows, terms)
        anchor_keys = {
            (subject.platform, subject.bot, subject.id) for subject in context.anchors
        }
        semantic, vector_scored, vector_degraded = await self._semantic_scores(
            rows, query
        )
        degraded: list[MemoryDegradation] = []
        if vector_degraded:
            degraded.append("vector")
        if context.membership_degraded:
            degraded.append("membership")
        ranked = [
            _Ranked(
                row=row,
                lexical=lexical.get(row.id, 0.0),
                semantic=semantic.get(row.id, 0.0),
                anchor=(row.subject_platform, row.subject_bot, row.subject_id)
                in anchor_keys,
            )
            for row in rows
        ]
        selected, dropped, over_budget = _select(
            ranked,
            limit=limit,
            budget_tokens=budget_tokens,
            has_signal=any(value.lexical > 0 or value.semantic > 0 for value in ranked),
        )
        truncated = (
            filters.visible_total > len(rows)
            or dropped > 0
            or (len(selected) >= limit and len(ranked) > len(selected))
        )
        status: MemoryStatus
        if over_budget:
            status = "over_budget"
        elif not selected:
            status = "truncated" if filters.visible_total > len(rows) else "no_hit"
        elif truncated:
            status = "truncated"
        else:
            status = "complete"
        async with self._gate.read() as session:
            evidence = await self._evidence(
                session, tuple(value.row for value in selected)
            )
        items = []
        for value in selected:
            item = project(value.row, evidence.get(value.row.id, ()))
            expired = (
                value.row.valid_until_ms is not None
                and value.row.valid_until_ms < context.now_ms
            )
            items.append(
                item.model_copy(
                    update={
                        "historical": value.row.currency != "current"
                        or value.row.access == "archived"
                        or expired
                    }
                )
            )
        return MemoryPack(
            groups=_group(selected, items),
            status=status,
            degraded=tuple(degraded),
            coverage=MemoryCoverage(
                visible_total=filters.visible_total,
                candidates=len(rows),
                vector_scored=vector_scored,
                visible_subjects=filters.visible_subjects,
            ),
            tokens=sum(_item_tokens(item) for item in items),
            dropped=dropped,
        )

    async def _filters(
        self,
        session: AsyncSession,
        context: AccessContext,
        *,
        include_historical: bool,
        include_archived: bool,
        time_valid: bool,
    ) -> _Filters:
        """Build hard filters before any scoring statistic is calculated."""
        clauses: list[ColumnElement[bool]] = [MemoryItemRow.lifecycle == "present"]
        if not include_historical:
            clauses.append(MemoryItemRow.currency == "current")
        if time_valid:
            clauses.append(MemoryItemRow.valid_from_ms <= context.now_ms)
            clauses.append(
                or_(
                    MemoryItemRow.valid_until_ms.is_(None),
                    MemoryItemRow.valid_until_ms >= context.now_ms,
                )
            )
        if not include_archived:
            clauses.append(MemoryItemRow.access == "active")
        conversation = and_(
            MemoryItemRow.scope == "conversation",
            MemoryItemRow.channel_id == context.channel.id,
            MemoryItemRow.audience == "conversation",
        )
        if context.channel.kind == "private":
            personal = and_(
                MemoryItemRow.scope == "personal",
                MemoryItemRow.audience.in_(("private", "groups")),
                or_(
                    MemoryItemRow.subject_id == context.channel.target,
                    MemoryItemRow.subject_id.in_(
                        tuple(subject.id for subject in context.speakers)
                    ),
                ),
            )
        else:
            members = context.members or ()
            personal = and_(
                MemoryItemRow.scope == "personal",
                MemoryItemRow.audience == "groups",
                _subject_in(members),
            )
        clauses.append(or_(conversation, personal))
        visible_total = int(
            await session.scalar(select(func.count(MemoryItemRow.id)).where(*clauses))
            or 0
        )
        distinct = (
            select(
                MemoryItemRow.subject_platform,
                MemoryItemRow.subject_bot,
                MemoryItemRow.subject_id,
            )
            .where(*clauses)
            .distinct()
            .subquery()
        )
        visible_subjects = int(
            await session.scalar(select(func.count()).select_from(distinct)) or 0
        )
        return _Filters(
            clauses=tuple(clauses),
            visible_total=visible_total,
            visible_subjects=visible_subjects,
        )

    async def _candidates(
        self, session: AsyncSession, context: AccessContext, filters: _Filters
    ) -> tuple[MemoryItemRow, ...]:
        """Narrow to a bounded pool with subject anchors taking priority."""
        anchors = context.anchors
        anchored = case((_subject_in(anchors), 1), else_=0)
        return tuple(
            await session.scalars(
                select(MemoryItemRow)
                .where(*filters.clauses)
                .order_by(
                    anchored.desc(),
                    MemoryItemRow.recorded_at_ms.desc(),
                    MemoryItemRow.id,
                )
                .limit(MAX_CANDIDATE_ITEMS)
            )
        )

    async def _evidence(
        self, session: AsyncSession, rows: tuple[MemoryItemRow, ...]
    ) -> dict[str, tuple[MemoryEvidenceRow, ...]]:
        """Load ordered evidence for the entire narrowed candidate pool."""
        if not rows:
            return {}
        evidence_rows = await session.scalars(
            select(MemoryEvidenceRow)
            .where(MemoryEvidenceRow.memory_id.in_(tuple(row.id for row in rows)))
            .order_by(MemoryEvidenceRow.memory_id, MemoryEvidenceRow.ordinal)
        )
        grouped: dict[str, list[MemoryEvidenceRow]] = {}
        for row in evidence_rows:
            grouped.setdefault(row.memory_id, []).append(row)
        return {key: tuple(values) for key, values in grouped.items()}

    async def _semantic_scores(
        self, rows: tuple[MemoryItemRow, ...], query: str
    ) -> tuple[dict[str, float], int, bool]:
        """Score candidates against query embeddings within the same narrowed pool."""
        return await self._index.scores(rows, query)


def _subject_in(subjects: tuple[MemorySubject, ...]) -> ColumnElement[bool]:
    """Build a portable predicate matching any exact subject triple."""
    predicates = [
        and_(
            MemoryItemRow.subject_platform == subject.platform,
            MemoryItemRow.subject_bot == subject.bot,
            MemoryItemRow.subject_id == subject.id,
        )
        for subject in subjects
    ]
    if not predicates:
        return MemoryItemRow.id.is_(None)
    return or_(*predicates)


def _lexical_scores(
    rows: tuple[MemoryItemRow, ...], terms: tuple[str, ...]
) -> dict[str, float]:
    """Calculate BM25 statistics only inside the hard-filtered candidate pool."""
    projections = {row.id: text.load_terms(row.lexical_terms) for row in rows}
    document_frequency = {
        term: sum(1 for values in projections.values() if term in values)
        for term in terms
    }
    corpus = len(rows)
    average = sum(row.token_count for row in rows) / max(1, corpus)
    scores: dict[str, float] = {}
    for row in rows:
        score = 0.0
        values = projections[row.id]
        for term in terms:
            frequency = values.get(term, 0)
            if frequency <= 0:
                continue
            df = document_frequency[term]
            inverse = math.log1p((corpus - df + 0.5) / (df + 0.5))
            length = frequency + BM25_K1 * (
                1 - BM25_B + BM25_B * row.token_count / max(1.0, average)
            )
            score += inverse * frequency * (BM25_K1 + 1) / length
        scores[row.id] = score
    normalized = _normalize(scores.values())
    return {row.id: normalized[index] for index, row in enumerate(rows)}


def _normalize(values: Iterable[float]) -> list[float]:
    """Min-max normalize one path while preserving equal positive and zero pools."""
    scores = list(values)
    if not scores:
        return []
    highest = max(scores)
    lowest = min(scores)
    if highest == lowest:
        return [1.0 if highest > 0 else 0.0 for _ in scores]
    difference = highest - lowest
    return [(score - lowest) / difference for score in scores]


def _select(
    ranked: list[_Ranked],
    *,
    limit: int,
    budget_tokens: int | None,
    has_signal: bool,
) -> tuple[list[_Ranked], int, bool]:
    """Reserve two path heads, then fill by score within the item and token budget."""
    if not ranked or not has_signal:
        return [], 0, False
    ordered = sorted(ranked, key=cmp_to_key(_compare))
    lexical = sorted(
        (value for value in ranked if value.lexical > 0),
        key=cmp_to_key(_compare_lexical),
    )[:HEAD_PER_PATH]
    semantic = sorted(
        (value for value in ranked if value.semantic > 0),
        key=cmp_to_key(_compare_semantic),
    )[:HEAD_PER_PATH]
    head: list[_Ranked] = []
    seen: set[str] = set()
    for index in range(max(len(lexical), len(semantic))):
        for value in (
            lexical[index] if index < len(lexical) else None,
            semantic[index] if index < len(semantic) else None,
        ):
            if value is not None and value.row.id not in seen:
                seen.add(value.row.id)
                head.append(value)
    order = [
        *head,
        *(value for value in ordered if value.row.id not in seen and value.score > 0),
    ]
    selected: list[_Ranked] = []
    tokens = 0
    dropped = 0
    for index, value in enumerate(order):
        if len(selected) >= limit:
            dropped += len(order) - index
            break
        cost = _item_tokens(project(value.row))
        if budget_tokens is not None and tokens + cost > budget_tokens:
            dropped += len(order) - index
            break
        selected.append(value)
        tokens += cost
    over_budget = not selected and bool(order) and budget_tokens is not None
    return selected, dropped, over_budget


def _group(selected: list[_Ranked], items: list[MemoryItem]) -> tuple[MemoryGroup, ...]:
    """Group packaged items by subject, ordering groups by their best score."""
    order: dict[str, float] = {}
    grouped: dict[str, list[MemoryItem]] = {}
    for value, item in zip(selected, items, strict=True):
        key = value.row.subject_platform, value.row.subject_bot, value.row.subject_id
        identity = ":".join(key)
        order[identity] = max(order.get(identity, 0.0), value.score)
        grouped.setdefault(identity, []).append(item)
    groups = []
    for identity in sorted(order, key=lambda key: (-order[key], key)):
        values = grouped[identity]
        groups.append(MemoryGroup(subject=values[0].subject, items=tuple(values)))
    return tuple(groups)


def _compare(left: _Ranked, right: _Ranked) -> int:
    """Order by score with anchors acting only inside the same-score band."""
    if abs(left.score - right.score) > ANCHOR_TIE_EPSILON:
        return -1 if left.score > right.score else 1
    if left.anchor != right.anchor:
        return -1 if left.anchor else 1
    if left.row.recorded_at_ms != right.row.recorded_at_ms:
        return -1 if left.row.recorded_at_ms > right.row.recorded_at_ms else 1
    return -1 if left.row.id < right.row.id else 1


def _compare_lexical(left: _Ranked, right: _Ranked) -> int:
    """Rank lexical heads by their own path score and deterministic tie-breakers."""
    return _path_compare(left, right, lambda value: value.lexical)


def _compare_semantic(left: _Ranked, right: _Ranked) -> int:
    """Rank semantic heads by their own path score and deterministic tie-breakers."""
    return _path_compare(left, right, lambda value: value.semantic)


def _path_compare(
    left: _Ranked, right: _Ranked, score: Callable[[_Ranked], float]
) -> int:
    """Compare one path's scores before shared recency and identity ties."""
    left_score = score(left)
    right_score = score(right)
    if abs(left_score - right_score) > ANCHOR_TIE_EPSILON:
        return -1 if left_score > right_score else 1
    if left.anchor != right.anchor:
        return -1 if left.anchor else 1
    if left.row.recorded_at_ms != right.row.recorded_at_ms:
        return -1 if left.row.recorded_at_ms > right.row.recorded_at_ms else 1
    return -1 if left.row.id < right.row.id else 1


def _item_tokens(item: MemoryItem) -> int:
    """Estimate one whole-item token cost with the Harness UTF-8/3 convention."""
    encoded = len(json.dumps(item.model_dump(mode="json"), ensure_ascii=False).encode())
    return math.ceil(encoded / 3) + ITEM_TOKEN_OVERHEAD
