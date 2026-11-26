"""Own process-local heuristic warm-session state and bounded card lifetimes."""

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field

from apeiria.harness.types import Value, WarmCard
from apeiria.messaging import MessageRef
from apeiria.models import (
    CacheRetention,
    ModelRef,
    ReasoningLevel,
    TranscriptMessage,
    WireProtocol,
)

WarmRoute = Literal["cold", "continuation", "expansion", "tangent"]
WarmState = Literal[
    "expired",
    "silent_closed",
    "ttl_closed",
    "tail_limit",
    "identity_changed",
    "source_invalid",
]

WARM_TTL_SECONDS = 60.0
SILENCE_TTL_SECONDS = 30.0
SILENT_ROUND_LIMIT = 2
DEFAULT_TAIL_TOKEN_CAP = 12_000


class WarmIdentity(Value):
    """Bind a warm prefix to the request identity that produced its bytes."""

    generation: int = Field(ge=0)
    persona_version: str | None = None
    prompt_version: str = Field(min_length=1, max_length=64)
    model: ModelRef
    protocol: WireProtocol = "chat_completions"
    compat: str = Field(pattern=r"^[0-9a-f]{64}$")
    options: str = Field(default="0" * 64, pattern=r"^[0-9a-f]{64}$")
    tools: str = Field(pattern=r"^[0-9a-f]{64}$")
    reasoning_level: ReasoningLevel | None = None
    cache_retention: CacheRetention = "none"
    session_id: str | None = Field(default=None, min_length=1, max_length=256)
    max_output_tokens: int | None = Field(default=None, gt=0)
    temperature: float | None = Field(default=None, ge=0, le=2, allow_inf_nan=False)


@dataclass(slots=True)
class WarmSession:
    """Hold one channel's mutable in-process prefix and card lifetimes."""

    channel_id: int
    identity: WarmIdentity
    prefix: tuple[TranscriptMessage, ...]
    through_id: int
    through_seq: int
    sources: tuple[MessageRef, ...] = ()
    cards: list[WarmCard] = field(default_factory=list)
    ended_at: float = 0.0
    last_spoke_at: float | None = None
    last_silent_end_at: float | None = None
    silent_rounds: int = 0
    tail_tokens: int = 0
    memory_digest: str = ""


class WarmSessions:
    """Own process-local warm sessions without writing Messaging or Run facts."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        ttl_seconds: float = WARM_TTL_SECONDS,
        silence_seconds: float = SILENCE_TTL_SECONDS,
        tail_token_cap: int = DEFAULT_TAIL_TOKEN_CAP,
    ) -> None:
        """Bind a monotonic clock and the calibrated warm boundaries."""
        self._clock = clock
        self._ttl_seconds = ttl_seconds
        self._silence_seconds = silence_seconds
        self._tail_token_cap = tail_token_cap
        self._sessions: dict[int, WarmSession] = {}

    def get(self, channel_id: int) -> WarmSession | None:
        """Return the current session without validating or extending it."""
        return self._sessions.get(channel_id)

    def age_ms(self, session: WarmSession) -> int:
        """Report a session's wall-clock age from its last completed run."""
        return max(0, int((self._clock() - session.ended_at) * 1000))

    def spoke_age_ms(self, session: WarmSession) -> int | None:
        """Report time since the session's last confirmed expression."""
        if session.last_spoke_at is None:
            return None
        return max(0, int((self._clock() - session.last_spoke_at) * 1000))

    @property
    def tail_token_cap(self) -> int:
        """Expose the calibrated absolute tail cap used by this registry."""
        return self._tail_token_cap

    def drop(self, channel_id: int) -> None:
        """Discard one channel's process-local state."""
        self._sessions.pop(channel_id, None)

    def freeze(  # noqa: PLR0913 - one frozen prefix needs its exact boundary.
        self,
        channel_id: int,
        identity: WarmIdentity,
        prefix: Iterable[TranscriptMessage],
        *,
        through_id: int,
        through_seq: int,
        cards: Iterable[WarmCard] = (),
        sources: Iterable[MessageRef] = (),
        tail_tokens: int = 0,
        memory_digest: str = "",
    ) -> WarmSession:
        """Install a new append-only prefix after a cold or expanded run."""
        session = WarmSession(
            channel_id=channel_id,
            identity=identity,
            prefix=tuple(prefix),
            through_id=through_id,
            through_seq=through_seq,
            sources=tuple(dict.fromkeys(sources)),
            cards=list(cards),
            ended_at=self._clock(),
            tail_tokens=tail_tokens,
            memory_digest=memory_digest,
        )
        self._sessions[channel_id] = session
        return session

    def expired(
        self,
        session: WarmSession,
        *,
        now: float | None = None,
        tail_token_cap: int | None = None,
    ) -> WarmState | None:
        """Return the first hard boundary that invalidates this session."""
        current = self._clock() if now is None else now
        if current - session.ended_at > self._ttl_seconds:
            return "expired"
        if session.silent_rounds >= SILENT_ROUND_LIMIT:
            return "silent_closed"
        if (
            session.last_silent_end_at is not None
            and current - session.last_silent_end_at > self._silence_seconds
        ):
            return "silent_closed"
        if session.cards and all(card.ttl <= 0 for card in session.cards):
            return "ttl_closed"
        cap = self._tail_token_cap if tail_token_cap is None else tail_token_cap
        if session.tail_tokens >= cap:
            return "tail_limit"
        return None

    @staticmethod
    def route(
        *,
        hit: bool,
        strong_anchor: bool,
    ) -> WarmRoute:
        """Classify a valid session's next wake without mutating card bytes."""
        if hit and strong_anchor:
            return "expansion"
        if hit:
            return "continuation"
        if strong_anchor:
            return "tangent"
        return "continuation"

    def note_end(
        self,
        channel_id: int,
        identity: WarmIdentity,
        *,
        spoke: bool,
        effective_progress: bool,
        hit_ids: Iterable[int] = (),
    ) -> WarmSession | None:
        """Apply one run's TTL/silence transitions or discard the session."""
        session = self._sessions.get(channel_id)
        if session is None or session.identity != identity:
            self.drop(channel_id)
            return None
        now = self._clock()
        hits = set(hit_ids)
        if spoke or effective_progress:
            reset: list[WarmCard] = []
            for card in session.cards:
                matched = any(reference.id in hits for reference in card.refs)
                value = card.initial_ttl if matched else max(0, card.ttl - 1)
                reset.append(card.model_copy(update={"ttl": value}))
            session.cards = reset
        if spoke:
            session.silent_rounds = 0
            session.last_spoke_at = now
            session.last_silent_end_at = None
        else:
            session.silent_rounds += 1
            session.last_silent_end_at = now
            if session.silent_rounds >= SILENT_ROUND_LIMIT:
                self.drop(channel_id)
                return None
        session.ended_at = now
        return session

    def extend_sources(
        self, channel_id: int, sources: Iterable[MessageRef]
    ) -> WarmSession | None:
        """Append source identities covered by the frozen prefix."""
        session = self._sessions.get(channel_id)
        if session is None:
            return None
        known = {reference.id for reference in session.sources}
        session.sources = (
            *session.sources,
            *(
                reference
                for reference in dict.fromkeys(sources)
                if reference.id not in known
            ),
        )
        return session

    def extend_cards(
        self, channel_id: int, cards: Iterable[WarmCard]
    ) -> WarmSession | None:
        """Append genuinely new cards without duplicating any source ref."""
        session = self._sessions.get(channel_id)
        if session is None:
            return None
        known = {reference.id for card in session.cards for reference in card.refs}
        for card in cards:
            if any(reference.id in known for reference in card.refs):
                continue
            session.cards.append(card)
            known.update(reference.id for reference in card.refs)
        return session

    def commit_tail(
        self,
        channel_id: int,
        messages: Iterable[TranscriptMessage],
        *,
        through_id: int,
        through_seq: int,
        tail_tokens: int,
        memory_digest: str = "",
    ) -> WarmSession | None:
        """Replace the stored prefix with the exact append-only run suffix."""
        session = self._sessions.get(channel_id)
        if session is None:
            return None
        session.prefix = tuple(messages)
        session.through_id = through_id
        session.through_seq = through_seq
        session.tail_tokens = tail_tokens
        session.memory_digest = memory_digest
        session.ended_at = self._clock()
        return session
