"""Pure ranking, excerpt and topology helpers for history retrieval."""

import hashlib
import math

from apeiria.db.models import RetrievalDocumentRow
from apeiria.messaging import Message
from apeiria.models import ModelRef, RerankRequest
from apeiria.retrieval.types import HistoryHit

MAX_RERANK_TEXT_CHARS = 8192
MAX_RERANK_INPUT_BYTES = 256 * 1024
MAX_RERANK_TIMEOUT_SECONDS = 30.0
MAX_EXCERPT_LENGTH = 320
EXCERPT_BEFORE = 112
EXCERPT_AFTER = 208
BM25_K1 = 1.2
BM25_B = 0.75
SILENCE_GAP_MS = 2 * 60 * 1000
PING_PONG_SPEAKERS = 2
MAX_TOPOLOGY_NEIGHBORS = 8


def bounded_rerank_request(
    model: ModelRef,
    query: str,
    sources: list[tuple[HistoryHit, Message]],
    top_n: int,
    timeout: float,
) -> tuple[RerankRequest, list[tuple[HistoryHit, Message]]] | None:
    """Build a rerank request within per-text and aggregate UTF-8 bounds."""
    candidate_texts: list[str] = []
    byte_budget = MAX_RERANK_INPUT_BYTES - len(query.encode("utf-8"))
    bounded_sources: list[tuple[HistoryHit, Message]] = []
    for hit, message in sources:
        if byte_budget <= 0:
            break
        encoded = message.text[:MAX_RERANK_TEXT_CHARS].encode("utf-8")
        bounded = encoded[:byte_budget].decode("utf-8", errors="ignore")
        if not bounded.strip():
            continue
        candidate_texts.append(bounded)
        bounded_sources.append((hit, message))
        byte_budget -= len(bounded.encode("utf-8"))
    if not bounded_sources:
        return None
    request = RerankRequest(
        model=model,
        query=query,
        candidates=tuple(candidate_texts),
        top_n=min(top_n, len(bounded_sources)),
        caller="apeiria.retrieval",
        purpose="history_search",
        timeout=min(MAX_RERANK_TIMEOUT_SECONDS, timeout),
    )
    return request, bounded_sources


def topology_side(
    anchor: Message, neighbors: tuple[Message, ...]
) -> tuple[tuple[Message, ...], bool]:
    """Select adjacent turns until silence or an unrelated speaker sequence."""
    speakers = {anchor.sender}
    previous = anchor
    selected: list[Message] = []
    complete = True
    stopped = False
    for index, message in enumerate(neighbors):
        if message.cleared or message.recalled:
            complete = False
            stopped = True
            break
        if abs(message_time_ms(message) - message_time_ms(previous)) > SILENCE_GAP_MS:
            stopped = True
            break
        if message.sender in speakers:
            selected.append(message)
        elif len(speakers) < PING_PONG_SPEAKERS:
            speakers.add(message.sender)
            selected.append(message)
        else:
            next_message = neighbors[index + 1] if index + 1 < len(neighbors) else None
            if (
                next_message is None
                or next_message.sender not in speakers
                or abs(message_time_ms(next_message) - message_time_ms(message))
                > SILENCE_GAP_MS
            ):
                stopped = True
                break
            selected.append(message)
        previous = message
    if not stopped and len(neighbors) == MAX_TOPOLOGY_NEIGHBORS:
        complete = False
    return tuple(selected), complete


def message_time_ms(message: Message) -> int:
    """Use the platform time when known, otherwise the durable receive time."""
    return (
        message.sent_at_ms if message.sent_at_ms is not None else message.created_at_ms
    )


def version(message: Message) -> str:
    """Hash searchable original text without copying it into the derived index."""
    return hashlib.sha256(message.text.encode("utf-8")).hexdigest()


def bm25(
    documents: dict[int, RetrievalDocumentRow],
    frequencies: dict[int, dict[str, int]],
    document_frequency: dict[str, int],
    corpus_count: int,
    average_length: float,
) -> dict[int, float]:
    """Score channel-only postings using BM25 with bounded, deterministic terms."""
    scores: dict[int, float] = {}
    for identity, values in frequencies.items():
        document = documents[identity]
        score = 0.0
        for term, frequency in values.items():
            df = document_frequency[term]
            inverse = math.log1p((corpus_count - df + 0.5) / (df + 0.5))
            length_norm = frequency + BM25_K1 * (
                1 - BM25_B + BM25_B * document.token_count / max(1.0, average_length)
            )
            score += inverse * frequency * (BM25_K1 + 1) / length_norm
        scores[identity] = score
    return scores


def reciprocal_rank_score(
    identity: int, lexical: dict[int, int], semantic: dict[int, int]
) -> float:
    """Fuse ranks without comparing scores from different retrieval spaces."""
    return sum(
        1 / (60 + rank)
        for ranks in (lexical, semantic)
        if (rank := ranks.get(identity)) is not None
    )


def excerpt(
    text: str, positions: dict[str, tuple[tuple[int, int], ...]]
) -> tuple[str, bool, bool]:
    """Select a small original-text window around the first matched token span."""
    spans = sorted(span for values in positions.values() for span in values)
    if not spans or len(text) <= MAX_EXCERPT_LENGTH:
        return text[:MAX_EXCERPT_LENGTH], False, len(text) > MAX_EXCERPT_LENGTH
    first, last = spans[0][0], spans[0][1]
    start = max(0, first - EXCERPT_BEFORE)
    end = min(len(text), max(last + EXCERPT_AFTER, start + MAX_EXCERPT_LENGTH))
    return (
        ("…" if start else "") + text[start:end] + ("…" if end < len(text) else ""),
        start > 0,
        end < len(text),
    )
