"""Measure prior channel terms before the active retrieval batch contributes."""

import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, case, distinct, func, select

from apeiria.db import DbWriteGate
from apeiria.db.models import RetrievalDocumentRow, RetrievalTermRow
from apeiria.messaging import MAX_CURSOR, Message, MessageRef
from apeiria.retrieval.ports import RetrievalMessageFacts
from apeiria.retrieval.state import IndexState
from apeiria.retrieval.types import (
    AnchorTerm,
    HistoryAnchors,
    HistoryStatistics,
    SenderFrequency,
    TermStatistics,
)
from apeiria.text.tokenizer import Tokenizer

MAX_QUERY_TERMS = 16
MAX_QUERY_LENGTH = 512
MAX_CANDIDATE_TERM_LENGTH = 256
MAX_STAT_SENDERS = 8
MAX_STAT_INPUTS = 16
MIN_CANDIDATE_TERM_LENGTH = 2
MAX_CANDIDATE_INPUT_CHARS = 8192
MAX_CANDIDATE_TERMS = 16
MAX_ANCHOR_TERMS = 16
MAX_ANCHOR_BUCKETS = 8
MAX_ANCHOR_BUCKET_DAYS = 30
MIN_COOCCURRENCE_TERMS = 2
COMMON_HISTORY_THRESHOLD = 3
PERIODIC_HISTORY_THRESHOLD = 2
REPEATED_CURRENT_THRESHOLD = 2
MIN_ANCHOR_BUCKET_MESSAGES = 30
ANCHOR_NORMALIZE_MESSAGES = 30
STATISTIC_WINDOW_MS = 7 * 24 * 60 * 60 * 1000
STATISTIC_STOP_WORDS = frozenset(
    {
        "a",
        "about",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "do",
        "for",
        "from",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "just",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "with",
        "you",
        "一个",
        "一下",
        "不是",
        "什么",
        "以及",
        "但是",
        "也",
        "他们",
        "你",
        "你们",
        "可以",
        "因为",
        "在",
        "她",
        "它",
        "很",
        "怎么",
        "我们",
        "我",
        "所以",
        "是",
        "有",
        "没有",
        "这",
        "这个",
        "那",
        "那个",
        "都",
        "还",
    }
)


@dataclass(frozen=True, slots=True)
class StatsWindow:
    """Fix time bounds and an unambiguous sender for one statistics query."""

    recent_start: int
    previous_start: int
    personal_sender: str | None


def _entity_like(term: str) -> bool:
    """Recognize explicit Latin, numeric or symbol-bearing entity forms."""
    return any(
        character.isascii() and (character.isalnum() or character in "_-./:+#@")
        for character in term
    )


def _bucket_weight(count: int, total: int) -> int:
    """Normalize one bucket to the minimum human-message denominator."""
    if total < MIN_ANCHOR_BUCKET_MESSAGES:
        return 0
    return (count * ANCHOR_NORMALIZE_MESSAGES + total // 2) // total


class RetrievalStatistics:
    """Aggregate indexed term statistics without writing the index."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: RetrievalMessageFacts,
        tokenizer: Tokenizer,
        state: Callable[[int], Awaitable[IndexState | None]],
    ) -> None:
        """Bind read access, the shared tokenizer and detached state reader."""
        self._gate = gate
        self._messages = messages
        self._tokenizer = tokenizer
        self._state = state

    async def statistics(
        self,
        channel_id: int,
        query: str | None,
        *,
        inputs: tuple[MessageRef, ...],
    ) -> HistoryStatistics:
        """Measure prior channel terms before the active human batch contributes."""
        if (
            not 1 <= channel_id <= MAX_CURSOR
            or (query is not None and not 1 <= len(query) <= MAX_QUERY_LENGTH)
            or not 1 <= len(inputs) <= MAX_STAT_INPUTS
            or len(set(inputs)) != len(inputs)
            or any(reference.channel_id != channel_id for reference in inputs)
        ):
            raise ValueError("历史统计范围无效")
        sources = tuple(
            [await self._messages.resolve(reference) for reference in inputs]
        )
        if any(
            message.direction != "in"
            or message.sender_kind != "user"
            or message.origin.kind not in {"human", "unknown"}
            for message in sources
        ):
            raise ValueError("历史统计需要当前批次的有效人类消息")
        senders = {message.sender for message in sources}
        personal_sender = next(iter(senders)) if len(senders) == 1 else None
        before_id = min(reference.id for reference in inputs)
        candidate_truncated = False
        if query is None:
            candidate_counts: Counter[str] = Counter()
            for source in sources:
                text = source.text[:MAX_CANDIDATE_INPUT_CHARS]
                candidate_truncated |= len(text) < len(source.text)
                candidate_counts.update(
                    {
                        token.term
                        for token in self._tokenizer.words(text)
                        if MIN_CANDIDATE_TERM_LENGTH
                        <= len(token.term)
                        <= MAX_CANDIDATE_TERM_LENGTH
                        and token.term not in STATISTIC_STOP_WORDS
                    }
                )
            ordered_candidates = sorted(
                candidate_counts,
                key=lambda term: (-candidate_counts[term], -len(term), term),
            )
            candidate_truncated |= len(ordered_candidates) > MAX_CANDIDATE_TERMS
            terms = tuple(ordered_candidates[:MAX_CANDIDATE_TERMS])
        else:
            tokens = self._tokenizer.tokenize(query)
            unique_terms = tuple(dict.fromkeys(token.term for token in tokens))
            candidate_truncated = len(unique_terms) > MAX_QUERY_TERMS
            terms = unique_terms[:MAX_QUERY_TERMS]
        state = await self._state(channel_id)
        cursor = state.message_cursor if state else 0
        complete = bool(state and state.history_complete and cursor >= before_id)
        if not terms:
            return HistoryStatistics(
                terms=(),
                cooccurrence_messages=0,
                complete=complete,
                indexed_through=cursor,
                evaluated_before_id=before_id,
                candidate_truncated=candidate_truncated,
            )
        now_ms = time.time_ns() // 1_000_000
        window = StatsWindow(
            recent_start=now_ms - STATISTIC_WINDOW_MS,
            previous_start=now_ms - 2 * STATISTIC_WINDOW_MS,
            personal_sender=personal_sender,
        )
        values = tuple(
            [
                await self._term_statistics(
                    channel_id,
                    term,
                    before_id,
                    window,
                )
                for term in terms
            ]
        )
        cooccurrence = await self._cooccurrence(channel_id, terms, before_id)
        return HistoryStatistics(
            terms=values,
            cooccurrence_messages=cooccurrence,
            complete=complete,
            indexed_through=cursor,
            evaluated_before_id=before_id,
            candidate_truncated=candidate_truncated,
        )

    async def anchors(
        self,
        channel_id: int,
        inputs: tuple[MessageRef, ...],
        *,
        bucket_days: int = 7,
        bucket_count: int = 4,
    ) -> HistoryAnchors:
        """Classify current human terms against fixed historical calendar buckets."""
        if (
            not 1 <= channel_id <= MAX_CURSOR
            or not 1 <= len(inputs) <= MAX_STAT_INPUTS
            or len(set(inputs)) != len(inputs)
            or any(reference.channel_id != channel_id for reference in inputs)
            or not 1 <= bucket_days <= MAX_ANCHOR_BUCKET_DAYS
            or not 1 <= bucket_count <= MAX_ANCHOR_BUCKETS
        ):
            raise ValueError("历史锚点统计范围无效")
        sources = tuple(
            [await self._messages.resolve(reference) for reference in inputs]
        )
        if any(
            message.direction != "in"
            or message.sender_kind != "user"
            or message.origin.kind not in {"human", "unknown"}
            for message in sources
        ):
            raise ValueError("历史锚点统计需要当前批次的有效人类消息")
        before_id = min(reference.id for reference in inputs)
        terms, counts, candidate_truncated = self._candidate_terms(sources)
        state = await self._state(channel_id)
        cursor = state.message_cursor if state else 0
        complete = bool(state and state.history_complete and cursor >= before_id)
        now_ms = time.time_ns() // 1_000_000
        bucket_ms = bucket_days * 24 * 60 * 60 * 1000
        if not terms:
            return HistoryAnchors(
                terms=(),
                bucket_days=bucket_days,
                bucket_count=bucket_count,
                bucket_human_messages=(0,) * bucket_count,
                min_bucket_messages=MIN_ANCHOR_BUCKET_MESSAGES,
                complete=complete,
                indexed_through=cursor,
                evaluated_before_id=before_id,
                candidate_truncated=candidate_truncated,
            )
        values, buckets_total = await self._bucket_counts(
            channel_id, terms, before_id, now_ms, bucket_ms, bucket_count
        )
        anchors = self._anchor_values(terms, counts, values, buckets_total)
        anchors.sort(
            key=lambda item: (
                {"burst": 0, "periodic": 1, "common": 2}[item.kind],
                -item.current_messages,
                item.history_weight,
                -len(item.term),
                item.term,
            )
        )
        return HistoryAnchors(
            terms=tuple(anchors),
            bucket_days=bucket_days,
            bucket_count=bucket_count,
            bucket_human_messages=buckets_total,
            min_bucket_messages=MIN_ANCHOR_BUCKET_MESSAGES,
            complete=complete,
            indexed_through=cursor,
            evaluated_before_id=before_id,
            candidate_truncated=candidate_truncated,
        )

    def _candidate_terms(
        self, sources: tuple[Message, ...]
    ) -> tuple[tuple[str, ...], Counter[str], bool]:
        """Select bounded current terms that can anchor historical buckets."""
        counts: Counter[str] = Counter()
        candidate_truncated = False
        for source in sources:
            text = source.text[:MAX_CANDIDATE_INPUT_CHARS]
            candidate_truncated |= len(text) < len(source.text)
            counts.update(
                {
                    token.term
                    for token in self._tokenizer.tokenize(text)
                    if MIN_CANDIDATE_TERM_LENGTH
                    <= len(token.term)
                    <= MAX_CANDIDATE_TERM_LENGTH
                    and token.term not in STATISTIC_STOP_WORDS
                }
            )
        ordered = sorted(
            counts,
            key=lambda term: (-counts[term], -len(term), term),
        )
        selected: list[str] = []
        for term in ordered:
            if any(
                term != longer and counts[term] == counts[longer] and term in longer
                for longer in selected
            ):
                continue
            if len(selected) >= MAX_ANCHOR_TERMS:
                candidate_truncated = True
                break
            selected.append(term)
        return tuple(selected), counts, candidate_truncated

    async def _bucket_counts(
        self,
        channel_id: int,
        terms: tuple[str, ...],
        before_id: int,
        now_ms: int,
        bucket_ms: int,
        bucket_count: int,
    ) -> tuple[dict[str, list[int]], tuple[int, ...]]:
        """Aggregate prior term and total human messages by fixed calendar bucket."""
        bucket_expr = case(
            *[
                (
                    RetrievalDocumentRow.created_at_ms
                    >= now_ms - (index + 1) * bucket_ms,
                    index,
                )
                for index in range(bucket_count - 1)
            ],
            else_=bucket_count - 1,
        )
        statement = (
            select(
                RetrievalTermRow.term,
                bucket_expr,
                func.count(distinct(RetrievalTermRow.message_id)),
            )
            .join(
                RetrievalDocumentRow,
                RetrievalDocumentRow.message_id == RetrievalTermRow.message_id,
            )
            .where(
                RetrievalTermRow.channel_id == channel_id,
                RetrievalTermRow.term.in_(terms),
                RetrievalDocumentRow.message_id < before_id,
                RetrievalDocumentRow.created_at_ms >= now_ms - bucket_count * bucket_ms,
                RetrievalDocumentRow.sender_kind == "user",
                RetrievalDocumentRow.origin_kind.in_(("human", "unknown")),
            )
            .group_by(RetrievalTermRow.term, bucket_expr)
        )
        total_statement = (
            select(
                bucket_expr,
                func.count(distinct(RetrievalDocumentRow.message_id)),
            )
            .where(
                RetrievalDocumentRow.channel_id == channel_id,
                RetrievalDocumentRow.message_id < before_id,
                RetrievalDocumentRow.created_at_ms >= now_ms - bucket_count * bucket_ms,
                RetrievalDocumentRow.sender_kind == "user",
                RetrievalDocumentRow.origin_kind.in_(("human", "unknown")),
            )
            .group_by(bucket_expr)
        )
        values: dict[str, list[int]] = {term: [0] * bucket_count for term in terms}
        totals = [0] * bucket_count
        async with self._gate.read() as session:
            for term, bucket, count in await session.execute(statement):
                values[term][int(bucket)] = int(count)
            for bucket, count in await session.execute(total_statement):
                totals[int(bucket)] = int(count)
        return values, tuple(reversed(totals))

    def _anchor_values(
        self,
        terms: tuple[str, ...],
        counts: Counter[str],
        values: dict[str, list[int]],
        buckets_total: tuple[int, ...],
    ) -> list[AnchorTerm]:
        """Classify each selected term from its historical bucket distribution."""
        anchors: list[AnchorTerm] = []
        for term in terms:
            buckets = tuple(reversed(values[term]))
            weights = tuple(
                _bucket_weight(count, total)
                for count, total in zip(buckets, buckets_total, strict=True)
            )
            history = sum(buckets)
            history_weight = sum(weights)
            kind: Literal["burst", "periodic", "common"] = (
                "common"
                if history_weight >= COMMON_HISTORY_THRESHOLD
                else "periodic"
                if history_weight == PERIODIC_HISTORY_THRESHOLD
                else "burst"
            )
            anchors.append(
                AnchorTerm(
                    term=term,
                    current_messages=counts[term],
                    bucket_messages=buckets,
                    bucket_weights=weights,
                    history_messages=history,
                    history_weight=history_weight,
                    kind=kind,
                    focus_eligible=kind == "burst"
                    or (
                        kind == "periodic"
                        and counts[term] >= REPEATED_CURRENT_THRESHOLD
                    )
                    or (_entity_like(term) and history_weight <= 1),
                )
            )
        return anchors

    async def _term_statistics(
        self,
        channel_id: int,
        term: str,
        before_id: int,
        window: StatsWindow,
    ) -> TermStatistics:
        """Aggregate one indexed term within its bounded channel and time scope."""
        statement = (
            select(
                func.count(RetrievalTermRow.message_id),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                RetrievalDocumentRow.created_at_ms
                                >= window.recent_start,
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                and_(
                                    RetrievalDocumentRow.created_at_ms
                                    >= window.previous_start,
                                    RetrievalDocumentRow.created_at_ms
                                    < window.recent_start,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
            )
            .join(
                RetrievalDocumentRow,
                RetrievalDocumentRow.message_id == RetrievalTermRow.message_id,
            )
            .where(
                RetrievalTermRow.channel_id == channel_id,
                RetrievalTermRow.term == term,
                RetrievalDocumentRow.message_id < before_id,
            )
        )
        async with self._gate.read() as session:
            group_count, recent_count, previous_count = (
                await session.execute(statement)
            ).one()
            personal_count = None
            if window.personal_sender is not None:
                personal_count = int(
                    await session.scalar(
                        select(func.count(RetrievalTermRow.message_id))
                        .join(
                            RetrievalDocumentRow,
                            RetrievalDocumentRow.message_id
                            == RetrievalTermRow.message_id,
                        )
                        .where(
                            RetrievalTermRow.channel_id == channel_id,
                            RetrievalTermRow.term == term,
                            RetrievalDocumentRow.message_id < before_id,
                            RetrievalDocumentRow.sender == window.personal_sender,
                        )
                    )
                    or 0
                )
            speaker_rows = tuple(
                await session.execute(
                    select(
                        RetrievalDocumentRow.sender,
                        func.count(RetrievalTermRow.message_id),
                    )
                    .join(
                        RetrievalTermRow,
                        RetrievalTermRow.message_id == RetrievalDocumentRow.message_id,
                    )
                    .where(
                        RetrievalDocumentRow.channel_id == channel_id,
                        RetrievalTermRow.channel_id == channel_id,
                        RetrievalTermRow.term == term,
                        RetrievalDocumentRow.message_id < before_id,
                    )
                    .group_by(RetrievalDocumentRow.sender)
                    .order_by(
                        func.count(RetrievalTermRow.message_id).desc(),
                        RetrievalDocumentRow.sender,
                    )
                    .limit(MAX_STAT_SENDERS + 1)
                )
            )
            senders_truncated = len(speaker_rows) > MAX_STAT_SENDERS
            speaker_rows = speaker_rows[:MAX_STAT_SENDERS]
        return TermStatistics(
            term=term,
            group_messages=int(group_count),
            personal_messages=personal_count,
            recent_messages=int(recent_count),
            previous_messages=int(previous_count),
            senders=tuple(
                SenderFrequency(sender=sender, messages=int(count))
                for sender, count in speaker_rows
            ),
            senders_truncated=senders_truncated,
        )

    async def _cooccurrence(
        self, channel_id: int, terms: tuple[str, ...], before_id: int
    ) -> int:
        """Count prior documents containing every query term in this channel."""
        if len(terms) < MIN_COOCCURRENCE_TERMS:
            return 0
        statement = select(func.count()).select_from(
            select(RetrievalTermRow.message_id)
            .join(
                RetrievalDocumentRow,
                RetrievalDocumentRow.message_id == RetrievalTermRow.message_id,
            )
            .where(
                RetrievalTermRow.channel_id == channel_id,
                RetrievalTermRow.term.in_(terms),
                RetrievalDocumentRow.message_id < before_id,
            )
            .group_by(RetrievalTermRow.message_id)
            .having(func.count(distinct(RetrievalTermRow.term)) == len(terms))
            .subquery()
        )
        async with self._gate.read() as session:
            return int(await session.scalar(statement) or 0)
