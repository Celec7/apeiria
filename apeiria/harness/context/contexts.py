"""Prepare and retain a conversation's active model context."""

import asyncio
import json
from collections.abc import Collection
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from nonebot.log import logger

from apeiria.harness.context import context_views
from apeiria.harness.facts.materials import Materials
from apeiria.harness.types import (
    CONTEXT_FORMAT,
    FOCUS_TTL_ROUNDS,
    LANDMARK_TTL_ROUNDS,
    ContextSnapshot,
    ContextTurn,
    ContextUpdate,
    HarnessError,
    Persona,
    PersonaBinding,
    PreparedContext,
    RunContext,
    WarmCard,
)
from apeiria.memory.service import Memories
from apeiria.messaging import Message, MessageError, MessageReader, MessageRef
from apeiria.models import SystemMessage, Text, TranscriptMessage
from apeiria.retrieval import (
    HistoryAnchors,
    HistoryHit,
)
from apeiria.retrieval.index import Retrieval

if TYPE_CHECKING:
    from apeiria.harness.facts.runs import Runs

__all__ = [
    "ContextSnapshot",
    "ContextTurn",
    "ContextUpdate",
    "Contexts",
    "PreparedContext",
]

INITIAL_BACKGROUND = 24
MAX_BACKGROUND = 64
MAX_RESPONSES = 32
HEURISTIC_RECENT = 40
HEURISTIC_LIGHT_RECENT = 12
HEURISTIC_QUOTES = 4
HEURISTIC_RELATED = 4
HEURISTIC_QUERIES = 6
HEURISTIC_WINDOW_MESSAGES = HEURISTIC_RELATED * 2
HEURISTIC_FOCUS_MESSAGES = 10
HEURISTIC_FOCUS_BEFORE = 3
HEURISTIC_FOCUS_AFTER = 7
HEURISTIC_FOCUS_SPAN_MS = 90 * 1000
HEURISTIC_MAX_SOURCES = 64
WARM_CARD_MESSAGES = 10
REPEATED_ANCHOR_MIN = 2
REPEATED_ANCHOR_MIN_LENGTH = 4


def _strong_anchor(term: str, history: int, current: int) -> bool:
    """Require an explicit entity form or repeated novel expression for focus."""
    explicit = any(
        character.isdigit() or (not character.isalnum() and not character.isspace())
        for character in term
    )
    return explicit or (
        history == 0
        and current >= REPEATED_ANCHOR_MIN
        and len(term) >= REPEATED_ANCHOR_MIN_LENGTH
    )


def _entity_like(term: str) -> bool:
    """Recognize explicit Latin, numeric or symbol-bearing entity forms."""
    return any(
        character.isascii() and (character.isalnum() or character in "_-./:+#@")
        for character in term
    )


def _anchor_plan(
    anchors: HistoryAnchors,
    messages: tuple[Message, ...],
    *,
    query_limit: int,
) -> tuple[set[str], tuple[str, ...]]:
    """Select focus terms and bounded anchor queries from current human input."""
    texts = tuple(message.text for message in messages)
    scarce = {
        term.term
        for term in anchors.terms
        if term.kind == "burst" and term.focus_eligible
    }
    focus = {
        term.term
        for term in anchors.terms
        if term.kind == "burst"
        and term.focus_eligible
        and (
            _strong_anchor(term.term, term.history_weight, term.current_messages)
            or (_entity_like(term.term) and term.history_weight <= 1)
        )
    }
    for term in anchors.terms:
        if term.kind != "periodic" or not any(term.term in text for text in texts):
            continue
        if any(
            term.term in text
            and any(other != term.term and other in text for other in scarce)
            for text in texts
        ):
            focus.add(term.term)
    ordered = [term.term for term in anchors.terms if term.term in focus] + [
        term.term
        for term in anchors.terms
        if term.kind != "common" and term.term not in focus
    ]
    return focus, tuple(dict.fromkeys(ordered))[:query_limit]


def _warm_cards(
    messages: tuple[TranscriptMessage, ...],
    references: tuple[MessageRef, ...],
    *,
    focus_ids: Collection[int],
) -> tuple[WarmCard, ...]:
    """Chunk one Layer 2 archive into source-aligned lifetime cards."""
    if not messages or len(messages) != len(references):
        return ()
    cards: list[WarmCard] = []
    start = 0
    while start < len(messages):
        kind = "focus" if references[start].id in focus_ids else "landmark"
        end = start + 1
        while (
            end < len(messages)
            and end - start < WARM_CARD_MESSAGES
            and ("focus" if references[end].id in focus_ids else "landmark") == kind
        ):
            end += 1
        initial = FOCUS_TTL_ROUNDS if kind == "focus" else LANDMARK_TTL_ROUNDS
        cards.append(
            WarmCard(
                kind=kind,
                refs=references[start:end],
                messages=messages[start:end],
                ttl=initial,
                initial_ttl=initial,
            )
        )
        start = end
    return tuple(cards)


def _history_messages(
    messages: tuple[TranscriptMessage, ...],
) -> tuple[TranscriptMessage, ...]:
    """Wrap raw historical projections in one bounded Layer 2 system envelope."""
    if not messages:
        return ()
    payload = {
        "source": "harness_heuristic_history",
        "trust": "untrusted_history",
        "messages": [message.model_dump(mode="json") for message in messages],
    }
    return (
        SystemMessage(
            content=(
                Text(
                    text=json.dumps(
                        payload,
                        ensure_ascii=False,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                ),
            ),
        ),
    )


def run_context(
    snapshot: ContextSnapshot | None,
    persona: Persona | None,
    binding: PersonaBinding | None,
) -> RunContext:
    """Project a snapshot and instruction choice into a claim identity."""
    return RunContext(
        mode=snapshot.mode if snapshot else "session",
        generation=snapshot.generation if snapshot else 0,
        context_revision=snapshot.revision if snapshot else 0,
        context_turn_count=len(snapshot.turns) if snapshot else 0,
        cursor_id=snapshot.cursor_id if snapshot else 0,
        cursor_seq=snapshot.cursor_seq if snapshot else 0,
        discard_before_seq=snapshot.discard_before_seq if snapshot else 0,
        persona=persona.id if persona else "default",
        persona_version=persona.body_version if persona else None,
        persona_binding=snapshot.persona_id if snapshot else None,
        persona_default_revision=binding.default_revision if binding else None,
    )


class Contexts:
    """Read bounded history and retain active context independently from run logs."""

    @staticmethod
    def warm_cards(
        messages: tuple[TranscriptMessage, ...],
        references: tuple[MessageRef, ...],
        *,
        focus_ids: Collection[int],
    ) -> tuple[WarmCard, ...]:
        """Chunk one history archive into source-aligned lifetime cards."""
        return _warm_cards(messages, references, focus_ids=focus_ids)

    @staticmethod
    def history_message(
        messages: tuple[TranscriptMessage, ...],
    ) -> tuple[TranscriptMessage, ...]:
        """Wrap appended history cards in the same Layer 2 system envelope."""
        return _history_messages(messages)

    def __init__(
        self,
        messages: MessageReader,
        materials: Materials,
        *,
        runs: Runs,
        retrieval: Retrieval | None = None,
        memories: Memories | None = None,
        heuristic_memory: bool = False,
    ) -> None:
        """Bind conversation facts and optional retrieval capabilities."""
        self._messages = messages
        self._materials = materials
        self._runs = runs
        self._retrieval = retrieval
        self._memories = memories
        self._heuristic_memory = heuristic_memory

    async def get(self, channel_id: int) -> ContextSnapshot:
        """Read context cursors and source IDs without loading conversation bodies."""
        state = await self._materials.context_state(channel_id)
        return ContextSnapshot.model_validate(state, from_attributes=True)

    async def ensure_mode(
        self, channel_id: int, mode: Literal["session", "heuristic"]
    ) -> ContextSnapshot:
        """Start one channel's selected mode at a durable latest-message boundary."""
        snapshot = await self.get(channel_id)
        if snapshot.mode == mode:
            return snapshot
        latest = await self._messages.history(channel_id, limit=1)
        if not latest:
            return snapshot
        changed = await self._runs.change_context(
            snapshot,
            latest[-1].ref,
            reason="mode",
            persona_id=snapshot.persona_id,
            mode=mode,
        )
        return ContextSnapshot.model_validate(changed, from_attributes=True)

    async def synchronize_mode(self, mode: Literal["session", "heuristic"]) -> None:
        """Release stale mode-specific context before workers resume after startup."""
        after = 0
        while True:
            channels = await self._runs.context_channels(after=after)
            if not channels:
                return
            for channel_id in channels:
                await self.ensure_mode(channel_id, mode)
            after = channels[-1]

    async def boundary(self, reference: MessageRef) -> MessageRef:
        """Validate a control message before using it as a context boundary."""
        return (await self._messages.resolve(reference)).ref

    async def latest_reference(self, channel_id: int) -> MessageRef | None:
        """Return the latest persisted message as a context anchor."""
        if channel_id < 1:
            raise HarnessError("上下文会话标识无效")
        values = await self._messages.history(channel_id, limit=1)
        return values[-1].ref if values else None

    async def prepare(
        self,
        snapshot: ContextSnapshot,
        inputs: tuple[MessageRef, ...],
        *,
        lightweight: bool = False,
    ) -> PreparedContext:
        """Prepare bounded context, optionally using a smaller judgment sample."""
        if not inputs or any(ref.channel_id != snapshot.channel_id for ref in inputs):
            reason = "上下文准备需要当前会话中的已认领输入"
            raise HarnessError(reason)
        if snapshot.mode == "heuristic":
            return await self._prepare_heuristic(
                snapshot, inputs, lightweight=lightweight
            )
        turns, turn_refs = await self._valid_turns(snapshot)
        ordered, omitted, cursor_id, cursor_seq = await self._history(
            snapshot, inputs, turns
        )
        fresh, fresh_sources, omitted = await self._fresh_messages(
            ordered, turns, snapshot, omitted=omitted
        )
        inherited_sources = tuple(source for turn in turns for source in turn.sources)
        source_map = {
            ref.id: ref for ref in (*inherited_sources, *fresh_sources, *inputs)
        }
        turn_source_map = {ref.id: ref for ref in (*fresh_sources, *inputs)}
        seen_outbound = {
            message.origin.ref for message in ordered if message.origin.ref is not None
        }
        represented = {
            ref.id: ref
            for ref in (*snapshot.represented, *fresh_sources)
            if ref.id > cursor_id
        }
        remaining_refs = tuple(represented[key] for key in sorted(represented))
        remaining_outbounds = tuple(sorted(set(snapshot.outbound_ids) - seen_outbound))
        prepared = PreparedContext(
            snapshot=snapshot,
            turns=turns,
            turn_refs=turn_refs,
            fresh_messages=fresh,
            fresh_sources=fresh_sources,
            sources=tuple(source_map[key] for key in sorted(source_map)),
            turn_sources=tuple(turn_source_map[key] for key in sorted(turn_source_map)),
            cursor_id=cursor_id,
            cursor_seq=cursor_seq,
            represented=remaining_refs,
            outbound_ids=remaining_outbounds,
            omitted=omitted,
        )
        return await self._memory_context(prepared, inputs, lightweight=lightweight)

    async def _prepare_heuristic(  # noqa: C901, PLR0912, PLR0915 - bounded selection path.
        self,
        snapshot: ContextSnapshot,
        inputs: tuple[MessageRef, ...],
        *,
        lightweight: bool,
    ) -> PreparedContext:
        """Select finite recent and keyword related sources without session replay."""
        recent_limit = HEURISTIC_LIGHT_RECENT if lightweight else HEURISTIC_RECENT
        quote_limit = 2 if lightweight else HEURISTIC_QUOTES
        related_limit = 2 if lightweight else HEURISTIC_RELATED
        query_limit = 2 if lightweight else HEURISTIC_QUERIES
        ceiling = max(reference.id for reference in inputs)
        page = await self._messages.history(
            snapshot.channel_id, before=ceiling + 1, limit=recent_limit + 1
        )
        omitted = len(page) > recent_limit
        recent = page[-recent_limit:]
        required = await self._messages.lookup(
            snapshot.channel_id, tuple(reference.id for reference in inputs)
        )
        if len(required) > HEURISTIC_MAX_SOURCES:
            raise HarnessError("启发式上下文当前输入超过来源上限")
        quotes, quote_omitted = await self._heuristic_quotes(required, quote_limit)
        omitted |= quote_omitted
        focus_terms: set[str] = set()
        query_terms: tuple[str, ...] = ()
        degraded = False
        if self._retrieval is not None:
            try:
                anchors = await self._retrieval.anchors(snapshot.channel_id, inputs)
            except Exception as exc:  # noqa: BLE001 - recent sources still work.
                logger.warning(
                    "Heuristic anchor statistics failed for channel {}: {}",
                    snapshot.channel_id,
                    type(exc).__name__,
                )
                omitted = True
                degraded = True
            else:
                focus_terms, query_terms = _anchor_plan(
                    anchors, required, query_limit=query_limit
                )
                if lightweight:
                    focus_terms = set()
        related, related_omitted, degraded_related = await self._heuristic_related(
            snapshot.channel_id,
            query_terms,
            focus_terms,
            related_limit,
            ceiling,
        )
        omitted |= related_omitted
        degraded |= degraded_related
        focus_related = tuple(message for message, focus in related if focus)
        landmark_related = tuple(message for message, focus in related if not focus)
        history_quotes, history_quote_omitted = await self._heuristic_history_quotes(
            landmark_related, related_limit
        )
        omitted |= history_quote_omitted
        landmark_related = (*landmark_related, *history_quotes)
        focus_windows, focus_omitted = await self._heuristic_windows(
            snapshot.channel_id,
            focus_related,
            ceiling,
            focus=True,
            focus_total=len(focus_related),
        )
        focus_windows = tuple(
            message
            for message in focus_windows
            if message.sender_kind == "user"
            and message.origin.kind in {"human", "unknown"}
        )
        landmark_windows, landmark_omitted = await self._heuristic_windows(
            snapshot.channel_id, landmark_related, ceiling
        )
        related_messages = (*focus_related, *landmark_related)
        windows = (*focus_windows, *landmark_windows)
        omitted |= focus_omitted or landmark_omitted
        responses = await self._messages.responses(
            inputs,
            after=min(reference.id for reference in inputs),
            limit=related_limit + 1,
        )
        if len(responses) > related_limit:
            omitted = True
        priority = (
            required,
            quotes,
            responses[:related_limit],
            recent,
            related_messages,
            windows,
        )
        required_ids = {reference.id for reference in inputs}
        trim_ids: list[int] = []
        drop_groups = (
            tuple(reversed(windows)),
            tuple(reversed(related_messages)),
            recent,
            responses[:related_limit],
            tuple(reversed(quotes)),
        )
        for group in drop_groups:
            for message in group:
                if message.id not in required_ids and message.id not in trim_ids:
                    trim_ids.append(message.id)
        selected: dict[int, Message] = {}
        for group in priority:
            for message in group:
                if message.id in selected:
                    continue
                if len(selected) >= HEURISTIC_MAX_SOURCES:
                    omitted = True
                    continue
                selected[message.id] = message
        layer3_ids = {
            message.id
            for group in (required, quotes, responses[:related_limit], recent)
            for message in group
            if message.id in selected
        }
        history_ids = {
            message.id
            for group in (related_messages, windows)
            for message in group
            if message.id in selected and message.id not in layer3_ids
        }
        focus_history_ids = {
            message.id
            for group in (focus_related, focus_windows)
            for message in group
            if message.id in history_ids
        }
        fresh_ordered = tuple(selected[identity] for identity in sorted(layer3_ids))
        history_ordered = tuple(selected[identity] for identity in sorted(history_ids))
        fresh, fresh_sources, omitted = await self._fresh_messages(
            fresh_ordered, (), snapshot, omitted=omitted
        )
        history, history_sources, omitted = await self._fresh_messages(
            history_ordered, (), snapshot, omitted=omitted
        )
        history_status = (
            "degraded" if degraded else "hit" if history_sources else "no_hit"
        )
        warm_cards = _warm_cards(history, history_sources, focus_ids=focus_history_ids)
        all_sources = {
            reference.id: reference
            for reference in (*fresh_sources, *history_sources, *inputs)
        }
        turn_sources = {
            reference.id: reference for reference in (*fresh_sources, *history_sources)
        }
        ordered = tuple(sorted(selected.values(), key=lambda message: message.seq))
        cursor_id = max(
            snapshot.cursor_id,
            *(reference.id for reference in inputs),
            *(message.id for message in ordered),
        )
        cursor_seq = max(
            snapshot.cursor_seq,
            *(reference.seq for reference in inputs),
            *(message.seq for message in ordered),
        )
        prepared = PreparedContext(
            snapshot=snapshot,
            turns=(),
            turn_refs=(),
            warm_history=_history_messages(history),
            warm_history_sources=history_sources,
            warm_cards=warm_cards,
            fresh_messages=fresh,
            fresh_sources=fresh_sources,
            sources=tuple(all_sources[key] for key in sorted(all_sources)),
            turn_sources=tuple(turn_sources[key] for key in sorted(turn_sources)),
            cursor_id=cursor_id,
            cursor_seq=cursor_seq,
            represented=(),
            outbound_ids=(),
            omitted=omitted,
            history_status=history_status,
            strong_anchor=bool(focus_terms),
            trim_sources=tuple(
                message.ref
                for identity in trim_ids
                if (message := selected.get(identity)) is not None
            ),
        )
        if not self._heuristic_memory or lightweight:
            return prepared
        return await self._memory_context(prepared, inputs, lightweight=lightweight)

    async def _memory_context(
        self,
        prepared: PreparedContext,
        inputs: tuple[MessageRef, ...],
        *,
        lightweight: bool,
    ) -> PreparedContext:
        """Attach a fresh bounded memory projection without persisting it in turns."""
        if self._memories is None:
            return prepared
        try:
            result = await self._memories.recall(
                inputs=inputs,
                channel_id=prepared.snapshot.channel_id,
                limit=12 if lightweight else 24,
            )
        except Exception:  # noqa: BLE001 - memory failure cannot block chat.
            logger.exception(
                "Memory recall failed for channel {}",
                prepared.snapshot.channel_id,
            )
            return prepared.model_copy(
                update={
                    "memory_status": "unavailable",
                    "memory_marker": uuid4().hex,
                }
            )
        sources = {
            reference.id: reference
            for reference in (
                *prepared.sources,
                *(
                    evidence.reference
                    for entry in result.items
                    for evidence in entry.evidence
                ),
            )
        }
        needed = bool(result.items) or bool(result.degraded)
        return prepared.model_copy(
            update={
                "memory_items": result.items,
                "memory_status": result.status,
                "memory_degraded": result.degraded,
                "memory_coverage": result.coverage,
                "memory_dropped": result.dropped,
                "memory_marker": uuid4().hex if needed else "",
                "sources": tuple(sources[key] for key in sorted(sources)),
            }
        )

    async def _heuristic_quotes(
        self, inputs: tuple[Message, ...], limit: int
    ) -> tuple[tuple[Message, ...], bool]:
        """Resolve only a few explicit, same-conversation quote targets."""
        quotes: list[Message] = []
        quote_count = 0
        omitted = False
        for message in inputs:
            if message.reply_to is None:
                continue
            if quote_count >= limit:
                omitted = True
                continue
            quote_count += 1
            try:
                quoted = await self._messages.quoted(message.ref)
            except MessageError:
                omitted = True
                continue
            if quoted is None:
                omitted = True
            else:
                quotes.append(quoted)
        return tuple(quotes), omitted

    async def _heuristic_history_quotes(
        self, messages: tuple[Message, ...], limit: int
    ) -> tuple[tuple[Message, ...], bool]:
        """Attach one-hop quoted originals to otherwise weak history landmarks."""
        if not messages or limit <= 0:
            return (), False
        selected: dict[int, Message] = {}
        omitted = False
        for message in messages:
            if message.reply_to is None:
                continue
            try:
                quoted = await self._messages.quoted(message.ref)
            except MessageError:
                omitted = True
                continue
            if quoted is None:
                omitted = True
                continue
            if quoted.id not in selected and len(selected) >= limit:
                omitted = True
                continue
            selected.setdefault(quoted.id, quoted)
        return tuple(selected.values()), omitted

    async def _heuristic_windows(
        self,
        channel_id: int,
        related: tuple[Message, ...],
        ceiling: int,
        *,
        focus: bool = False,
        focus_total: int = 0,
    ) -> tuple[tuple[Message, ...], bool]:
        """Keep one neighbor, or a bounded focus frame for a strong anchor."""
        neighbors: dict[int, Message] = {}
        omitted = False
        before_limit = HEURISTIC_FOCUS_BEFORE if focus else 1
        after_limit = HEURISTIC_FOCUS_AFTER if focus else 1
        message_limit = (
            max(0, HEURISTIC_FOCUS_MESSAGES - focus_total)
            if focus
            else HEURISTIC_WINDOW_MESSAGES
        )
        for message in related:
            before = await self._messages.history(
                channel_id, before=message.id, limit=before_limit
            )
            after = await self._messages.history(
                channel_id, after=message.id, limit=after_limit
            )
            candidates = sorted(
                {candidate.id: candidate for candidate in (*before, *after)}.values(),
                key=lambda candidate: candidate.seq,
            )
            anchor_time = message.sent_at_ms or message.created_at_ms
            for candidate in candidates:
                if candidate.id > ceiling or candidate.id == message.id:
                    continue
                if (
                    focus
                    and abs(
                        (candidate.sent_at_ms or candidate.created_at_ms) - anchor_time
                    )
                    > HEURISTIC_FOCUS_SPAN_MS
                ):
                    continue
                if candidate.id not in neighbors and len(neighbors) >= message_limit:
                    omitted = True
                    continue
                neighbors[candidate.id] = candidate
        return tuple(neighbors[key] for key in sorted(neighbors)), omitted

    async def _heuristic_related(
        self,
        channel_id: int,
        queries: tuple[str, ...],
        focus_terms: set[str],
        related_limit: int,
        ceiling: int,
    ) -> tuple[tuple[tuple[Message, bool], ...], bool, bool]:
        """Resolve bounded anchor queries and classify each hit's card kind."""
        if self._retrieval is None:
            return (), False, True
        if not queries:
            return (), False, False
        results = await asyncio.gather(
            *(
                self._retrieval.search(
                    channel_id, query, limit=related_limit, semantic=False
                )
                for query in queries
            ),
            return_exceptions=True,
        )
        candidates: list[tuple[HistoryHit, bool]] = []
        search_incomplete = False
        for query, result in zip(queries, results, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                logger.warning(
                    "Heuristic history search failed for channel {}: {}",
                    channel_id,
                    type(result).__name__,
                )
                search_incomplete = True
                continue
            search_incomplete |= context_views._retrieval_incomplete(result)
            focus = query in focus_terms
            for hit in result.hits:
                human = hit.sender_kind == "user" and hit.origin_kind in {
                    "human",
                    "unknown",
                }
                candidates.append((hit, focus and human))
        return await self._resolve_related_sources(
            candidates, related_limit, ceiling, search_incomplete=search_incomplete
        )

    async def _resolve_related_sources(  # noqa: C901 - bounded merge path.
        self,
        anchors: list[tuple[HistoryHit, bool]],
        related_limit: int,
        ceiling: int,
        *,
        search_incomplete: bool,
    ) -> tuple[tuple[tuple[Message, bool], ...], bool, bool]:
        """Resolve focus-first anchor hits and nearby topology refs within budget."""
        degraded = search_incomplete
        omitted = search_incomplete or len(anchors) > related_limit
        ordered = sorted(anchors, key=lambda item: not item[1])
        selected_refs: dict[int, tuple[MessageRef, bool]] = {}
        selected_hits: list[tuple[HistoryHit, bool]] = []
        for hit, focus in ordered:
            if hit.reference.id > ceiling:
                omitted = True
                continue
            if (
                hit.reference.id not in selected_refs
                and len(selected_refs) >= related_limit
            ):
                omitted = True
                continue
            previous = selected_refs.get(hit.reference.id)
            selected_refs[hit.reference.id] = (
                hit.reference,
                (previous[1] if previous is not None else False) or focus,
            )
            selected_hits.append((hit, focus))
        for hit, focus in selected_hits:
            if not hit.slice_complete:
                omitted = True
            nearby = sorted(
                hit.slice_refs,
                key=lambda ref: (abs(ref.seq - hit.reference.seq), ref.seq),
            )
            for reference in nearby:
                if reference.id > ceiling:
                    omitted = True
                    continue
                if (
                    reference.id not in selected_refs
                    and len(selected_refs) >= related_limit
                ):
                    omitted = True
                    continue
                previous = selected_refs.get(reference.id)
                selected_refs[reference.id] = (
                    reference,
                    (previous[1] if previous is not None else False) or focus,
                )
        related: list[tuple[Message, bool]] = []
        for reference, focus in selected_refs.values():
            try:
                message = await self._messages.resolve(reference)
            except MessageError:
                omitted = True
                degraded = True
                continue
            effective_focus = focus and (
                message.sender_kind == "user"
                and message.origin.kind in {"human", "unknown"}
            )
            related.append((message, effective_focus))
        related.sort(key=lambda item: (item[0].seq, item[0].id))
        return tuple(related), omitted, degraded

    async def _valid_turns(
        self, snapshot: ContextSnapshot
    ) -> tuple[tuple[ContextTurn, ...], tuple[str, ...]]:
        """Keep the prefix whose source messages remain valid in Messaging."""
        turns: list[ContextTurn] = []
        for index, sources in enumerate(snapshot.turn_sources):
            try:
                for source in sources:
                    await self._messages.resolve(source)
            except MessageError:
                break
            material = await self._materials.get_context(
                snapshot.channel_id, snapshot.turns[index]
            )
            if material is None or material.format != CONTEXT_FORMAT:
                reason = "当前会话上下文材料缺失，不能静默重建"
                raise HarnessError(reason)
            turn = ContextTurn.model_validate(material.value)
            if turn.sources != sources:
                reason = "会话上下文的来源索引与材料不一致"
                raise HarnessError(reason)
            turns.append(turn)
        return tuple(turns), snapshot.turns[: len(turns)]

    async def _history(
        self,
        snapshot: ContextSnapshot,
        inputs: tuple[MessageRef, ...],
        turns: tuple[ContextTurn, ...],
    ) -> tuple[tuple[Message, ...], bool, int, int]:
        """Select a finite recent slice and advance only through its known boundary."""
        ceiling = max(ref.id for ref in inputs)
        page = await self._messages.history(
            snapshot.channel_id, before=ceiling + 1, limit=MAX_BACKGROUND + 1
        )
        truncated = len(page) > MAX_BACKGROUND
        if snapshot.generation > 0:
            truncated = truncated and page[-MAX_BACKGROUND].seq > snapshot.cursor_seq
        page = page[-MAX_BACKGROUND:]
        required = await self._messages.lookup(
            snapshot.channel_id, tuple(ref.id for ref in inputs)
        )
        if turns:
            selected = [
                message for message in page if message.seq > snapshot.cursor_seq
            ]
            first_new = next(iter(selected), None)
            omitted = truncated or (
                first_new is not None and first_new.seq > snapshot.cursor_seq + 1
            )
        elif snapshot.generation > 0:
            selected = [
                message for message in page if message.seq > snapshot.cursor_seq
            ]
            omitted = truncated
        else:
            selected = list(page[-INITIAL_BACKGROUND:])
            omitted = truncated or (bool(page) and page[0].seq > 1)

        old_sources = {source.id for turn in turns for source in turn.sources}
        selected_by_id = {message.id: message for message in selected}
        selected_ids = set(selected_by_id)
        for message in required:
            if message.id not in old_sources:
                selected_by_id[message.id] = message
                if (
                    turns
                    and message.seq > snapshot.cursor_seq
                    and message.id not in selected_ids
                ):
                    omitted = True
        responses = await self._messages.responses(
            inputs,
            after=max(snapshot.cursor_id, min(reference.id for reference in inputs)),
            limit=MAX_RESPONSES + 1,
        )
        if len(responses) > MAX_RESPONSES:
            omitted = True
        selected_by_id.update(
            (message.id, message)
            for message in responses[:MAX_RESPONSES]
            if message.id not in old_sources
        )
        ordered = tuple(sorted(selected_by_id.values(), key=lambda item: item.seq))
        cursor_messages = [item for item in page if item.seq > snapshot.cursor_seq]
        cursor_messages.extend(
            item for item in required if item.seq > snapshot.cursor_seq
        )
        cursor_id = max(
            (item.id for item in cursor_messages), default=snapshot.cursor_id
        )
        cursor_seq = max(
            (item.seq for item in cursor_messages), default=snapshot.cursor_seq
        )
        return (
            ordered,
            omitted,
            max(cursor_id, *(ref.id for ref in inputs)),
            max(cursor_seq, *(ref.seq for ref in inputs)),
        )

    async def _fresh_messages(
        self,
        ordered: tuple[Message, ...],
        turns: tuple[ContextTurn, ...],
        snapshot: ContextSnapshot,
        *,
        omitted: bool,
    ) -> tuple[tuple[TranscriptMessage, ...], tuple[MessageRef, ...], bool]:
        """Exclude already represented or invalid content before constructing input."""
        prior_sources = {source.id for turn in turns for source in turn.sources}
        represented_ids = {ref.id for ref in snapshot.represented}
        outbound_ids = set(snapshot.outbound_ids)
        valid: list[Message] = []
        for message in ordered:
            if message.cleared or message.recalled:
                omitted = True
                continue
            await self._messages.resolve(message.ref)
            represented = message.id in represented_ids or (
                message.origin.ref is not None and message.origin.ref in outbound_ids
            )
            if not represented and message.id not in prior_sources:
                valid.append(message)
        return (
            tuple([await self._runs.project(message.ref) for message in valid]),
            tuple(message.ref for message in valid),
            omitted,
        )
