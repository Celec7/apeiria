"""Project memory values and lexical terms without touching storage."""

import hashlib
import json
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable

from apeiria.messaging import MessageRef
from apeiria.text.tokenizer import Tokenizer

from .types import MAX_EVIDENCE_CHARS, MemoryOperationError, MemorySubject

MEMORY_LEXICAL_VERSION = 1
LEXICAL_PROJECTION_CHARS = 256
LEXICAL_TERM_LIMIT = 384
MAX_QUERY_CHARS = 2048


def normalize(value: str) -> str:
    """Normalize assertion and query text for deterministic lexical comparison."""
    return unicodedata.normalize("NFC", value).casefold()


def excerpt(text: str) -> str:
    """Derive one short evidence excerpt from an already verified message body."""
    value = text.strip()
    if not value:
        message = "证据消息没有可引用的文本"
        raise MemoryOperationError(message)
    return value[:MAX_EVIDENCE_CHARS]


def assertion_digest(assertion: str) -> str:
    """Hash a normalized assertion for idempotency without storing a second copy."""
    return hashlib.sha256(normalize(assertion).encode("utf-8")).hexdigest()


def evidence_digest(evidence: Iterable[MessageRef]) -> str:
    """Hash the ordered message identity set used by one memory proposal."""
    encoded = "|".join(f"{item.channel_id}:{item.id}:{item.seq}" for item in evidence)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def idempotency_key(
    run_id: str,
    intent: str,
    subject: MemorySubject,
    assertion: str,
    evidence: Iterable[MessageRef],
) -> str:
    """Build the durable Run-scoped identity for replay-safe write handling."""
    value = ":".join(
        (
            run_id,
            intent,
            subject.key,
            assertion_digest(assertion),
            evidence_digest(evidence),
        )
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def source_key(reference: MessageRef) -> str:
    """Return the message identity used by source-level exclusion locks."""
    return f"{reference.channel_id}:{reference.seq}"


def projection(assertion: str, tokenizer: Tokenizer) -> tuple[dict[str, int], int]:
    """Project the assertion prefix into bounded term frequencies and token count."""
    prefix = normalize(assertion[:LEXICAL_PROJECTION_CHARS])
    counts = Counter(token.term for token in tokenizer.words(prefix))
    selected = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[
        :LEXICAL_TERM_LIMIT
    ]
    terms = dict(sorted(selected))
    return terms, sum(terms.values())


def dump_terms(terms: dict[str, int]) -> str:
    """Encode projected frequencies deterministically for SQLite storage."""
    return json.dumps(terms, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def load_terms(value: str) -> dict[str, int]:
    """Decode persisted term frequencies, treating malformed rows as empty."""
    try:
        decoded = json.loads(value)
    except TypeError, ValueError:
        return {}
    if not isinstance(decoded, dict):
        return {}
    return {
        str(term): int(frequency)
        for term, frequency in decoded.items()
        if isinstance(frequency, int) and frequency > 0
    }


def query_terms(value: str, tokenizer: Tokenizer) -> tuple[str, ...]:
    """Return unique normalized query terms without mutating stored projections."""
    prefix = normalize(value)[:MAX_QUERY_CHARS]
    return tuple(sorted({token.term for token in tokenizer.words(prefix)}))


def now_ms() -> int:
    """Return the UTC wall-clock timestamp stored for memory mutations."""
    return time.time_ns() // 1_000_000
