"""Run bounded native tool-use turns from durable conversation references."""

import asyncio
import contextlib
import hashlib
import json
import time
from collections.abc import Callable, Collection, Iterator
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Literal

from nonebot.log import logger

from apeiria.harness.actions.service import (
    ActionDispatcher,
    Delivery,
    ExecutionScope,
    PokeReactor,
    Reactor,
    Sender,
)
from apeiria.harness.context import context_views
from apeiria.harness.context.contexts import (
    Contexts,
)
from apeiria.harness.context.warm import (
    WarmIdentity,
    WarmSession,
    WarmSessions,
)
from apeiria.harness.execution.budget import InputBudget, bound_request, for_request
from apeiria.harness.execution.framing import (
    PromptFraming,
    _attach_interaction_frame,
    _attach_participant_frame,
    _attach_time_frame,
    _is_time_frame_text,
    _time_frame_text,
    history_status_frame,
    replace_dynamic_frames,
    strip_dynamic_frames,
)
from apeiria.harness.execution.reads import ReadTracker
from apeiria.harness.execution.runner_compaction import compact, try_summarize
from apeiria.harness.execution.runner_context import (
    fence_after_memory_forget,
    input_message,
    inputs,
    steer,
)
from apeiria.harness.execution.runner_messages import (
    CONTEXT_GAP,
    CORRECTION,
    MAX_BACKGROUND_RESULTS_PER_STEP,
    PROMPT_VERSION,
    _background_task_frame,
    _context_update,
    _task_messages,
    tool_change_message,
)
from apeiria.harness.execution.supervision import Suggestion, observe
from apeiria.harness.execution.supervision import correction as watchdog_correction
from apeiria.harness.execution.tool_execution import ToolExecution
from apeiria.harness.facts.actions import ActionFacts
from apeiria.harness.facts.content import ContentReads
from apeiria.harness.facts.runs import Runs
from apeiria.harness.facts.steps import StepFacts
from apeiria.harness.facts.tasks import ToolTaskFacts
from apeiria.harness.facts.validation import trigger_sources, validate
from apeiria.harness.tools.definitions import Batch, Snapshot, Tools
from apeiria.harness.tools.executor import Policy, Reviewer
from apeiria.harness.types import (
    DEFAULT_PERSONA,
    FOCUS_TTL_ROUNDS,
    BackgroundTaskResult,
    BatchResult,
    ContextTurn,
    ExecutionError,
    PreparedContext,
    Run,
    StepStarted,
    ToolBatchError,
    ToolError,
    ToolOutput,
    WarmCard,
)
from apeiria.messaging import (
    Channel,
    MessageError,
    MessageRef,
    MessageService,
)
from apeiria.models import (
    GenerationConfig,
    GenerationRequest,
    GenerationResult,
    ModelCapabilities,
    ModelError,
    ModelRef,
    RecordError,
    SystemMessage,
    Text,
    ToolCall,
    ToolResultMessage,
    TranscriptMessage,
)
from apeiria.models.generation.transcript import transform
from apeiria.models.ports import ModelGenerator

if TYPE_CHECKING:
    from apeiria.harness.ports import SuperuserAuthority
    from apeiria.harness.tasks.agent import AgentTasks
    from apeiria.harness.tasks.tool import ToolTasks

__all__ = ["Delivery", "ExecutionError", "Runner"]

WARM_TAIL_MESSAGES = 64


def _warm_digest(value: object) -> str:
    """Hash one canonical identity payload without retaining its body."""
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _harness_session_id(channel_id: int) -> str:
    """Derive a stable opaque cache route without exposing the channel id."""
    value = hashlib.sha256(f"harness:{channel_id}".encode()).hexdigest()
    return value[:32]


def _message_tokens(messages: list[TranscriptMessage]) -> int:
    """Estimate appended tail size with the same conservative byte ratio."""
    if not messages:
        return 0
    encoded = json.dumps(
        [message.model_dump(mode="json") for message in messages],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    return max(1, len(encoded) // 3)


def _memory_digest(context: PreparedContext | None) -> str:
    """Hash durable memory material without volatile projection identity."""
    if context is None or not context.memory_marker:
        return ""
    return _warm_digest(
        {
            "items": [item.model_dump(mode="json") for item in context.memory_items],
            "status": context.memory_status,
            "degraded": list(context.memory_degraded),
            "coverage": context.memory_coverage.model_dump(mode="json"),
            "dropped": context.memory_dropped,
        }
    )


_HISTORY_TOOL_NAMES = frozenset({"search_history", "read_history", "trace_thread"})
_EVIDENCE_CARD_MESSAGES = 10


def _json_references(value: object, channel_id: int) -> Iterator[MessageRef]:
    """Yield source references from one bounded tool-result JSON value."""
    if isinstance(value, dict):
        if {"id", "channel_id", "seq"} <= value.keys():
            try:
                reference = MessageRef.model_validate(value)
            except ValueError:
                return
            if reference.channel_id == channel_id:
                yield reference
            return
        for item in value.values():
            yield from _json_references(item, channel_id)
    elif isinstance(value, list):
        for item in value:
            yield from _json_references(item, channel_id)


def _history_tool_references(
    messages: Collection[TranscriptMessage], channel_id: int
) -> tuple[MessageRef, ...]:
    """Find source references read by history tools in an existing prefix."""
    call_names: dict[str, str] = {}
    for message in messages:
        for item in getattr(message, "content", ()):
            if isinstance(item, ToolCall):
                call_names[item.id] = item.name
    found: dict[int, MessageRef] = {}
    for message in messages:
        texts: list[str] = []
        if isinstance(message, ToolResultMessage):
            name = message.tool_name or call_names.get(message.tool_call_id, "")
            if name in _HISTORY_TOOL_NAMES:
                texts.extend(
                    item.text for item in message.content if isinstance(item, Text)
                )
        for text in texts:
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                continue
            for reference in _json_references(value, channel_id):
                found.setdefault(reference.id, reference)
    return tuple(found.values())


def _projection_reference_ids(value: object) -> set[int]:
    """Extract source identities already present in prompt-visible projections."""
    if not isinstance(value, dict):
        return set()
    identities: set[int] = set()
    reference = value.get("reference")
    if isinstance(reference, dict):
        with contextlib.suppress(ValueError):
            identities.add(MessageRef.model_validate(reference).id)
    if value.get("source") == "harness_heuristic_history":
        nested = value.get("messages")
        if isinstance(nested, list):
            for item in nested:
                identities.update(_projection_reference_ids(item))
    content = value.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                continue
            try:
                nested = json.loads(item["text"])
            except json.JSONDecodeError:
                continue
            identities.update(_projection_reference_ids(nested))
    return identities


def _visible_reference_ids(messages: Collection[TranscriptMessage]) -> set[int]:
    """Report source identities already rendered as prompt-visible material."""
    identities: set[int] = set()
    for message in messages:
        role = getattr(message, "role", "")
        if role not in {"user", "system"}:
            continue
        content = getattr(message, "content", ())
        if not isinstance(content, tuple):
            continue
        for item in content:
            if not isinstance(item, Text):
                continue
            try:
                value = json.loads(item.text)
            except json.JSONDecodeError:
                continue
            if (
                role == "system"
                and isinstance(value, dict)
                and value.get("source") != "harness_heuristic_history"
            ):
                continue
            identities.update(_projection_reference_ids(value))
    return identities


def _card_messages(cards: tuple[WarmCard, ...]) -> tuple[TranscriptMessage, ...]:
    """Flatten cards in their frozen source order."""
    return tuple(message for card in cards for message in card.messages)


def _evidence_cards(
    references: tuple[MessageRef, ...], messages: tuple[TranscriptMessage, ...]
) -> tuple[WarmCard, ...]:
    """Chunk promoted history-tool sources into two-round evidence cards."""
    return tuple(
        WarmCard(
            kind="evidence",
            refs=references[index : index + _EVIDENCE_CARD_MESSAGES],
            messages=messages[index : index + _EVIDENCE_CARD_MESSAGES],
            ttl=FOCUS_TTL_ROUNDS,
            initial_ttl=FOCUS_TTL_ROUNDS,
        )
        for index in range(0, len(references), _EVIDENCE_CARD_MESSAGES)
    )


def _route_cards(context: PreparedContext, known: set[int]) -> tuple[WarmCard, ...]:
    """Build new retrieval cards that are absent from the active warm pool."""
    references: list[MessageRef] = []
    messages: list[TranscriptMessage] = []
    focus_ids: set[int] = set()
    seen = set(known)
    for card in context.warm_cards:
        for reference, message in zip(card.refs, card.messages, strict=True):
            if reference.id in seen:
                continue
            seen.add(reference.id)
            references.append(reference)
            messages.append(message)
            if card.kind == "focus":
                focus_ids.add(reference.id)
    return Contexts.warm_cards(
        tuple(messages),
        tuple(references),
        focus_ids=focus_ids,
    )


class Runner:
    """Own one bounded tool-use loop, leaving scheduling to the channel worker."""

    def __init__(  # noqa: PLR0913 - capability owners remain explicit.
        self,
        runs: Runs,
        *,
        steps: StepFacts,
        tasks: ToolTaskFacts,
        actions: ActionFacts,
        content: ContentReads,
        messages: MessageService,
        models: ModelGenerator,
        tools: Tools,
        sender: Sender,
        policy: Policy,
        reactor: Reactor | None = None,
        poker: PokeReactor | None = None,
        reviewer: Reviewer | None = None,
        agent_tasks: AgentTasks | None = None,
        superusers: SuperuserAuthority | None = None,
        allow_mention_all: bool = False,
        watchdog_model: ModelRef | None = None,
        watchdog_interval_steps: int = 4,
        warm: WarmSessions | None = None,
    ) -> None:
        """Bind fact owners and scoped delivery without importing platform objects."""
        self._runs = runs
        self._steps = steps
        self._tasks = tasks
        self._messages = messages
        self._models = models
        self._tools = tools
        self._agent_tasks = agent_tasks
        self._execution = ToolExecution(
            runs,
            steps,
            tasks,
            messages,
            tools,
            ActionDispatcher(
                actions,
                content,
                sender,
                reactor=reactor,
                poker=poker,
                allow_mention_all=allow_mention_all,
            ),
            policy=policy,
            superusers=superusers,
            reviewer=reviewer,
            agent_tasks=agent_tasks,
        )
        self._framing = PromptFraming(
            messages, is_superuser=self._execution.is_superuser
        )
        self._valid = partial(validate, runs, messages)
        self._watchdog_model = watchdog_model
        self._watchdog_interval_steps = watchdog_interval_steps
        self._warm = warm or WarmSessions()
        self._active: set[str] = set()

    @property
    def background_tasks(self) -> ToolTasks:
        """Expose the owned local task store without forwarding every command."""
        return self._execution.tasks

    async def execute(
        self,
        run: Run,
        model: ModelRef,
        *,
        owners: Callable[[], Collection[str]],
        persona: str = DEFAULT_PERSONA,
        context: PreparedContext | None = None,
        timeout: float = 300,  # noqa: ASYNC109 - shared wall-clock run budget.
        max_steps: int = 24,
        yield_event: asyncio.Event | None = None,
    ) -> Run:
        """Execute claimed input once, settling cancellation and failures explicitly."""
        if run.id in self._active:
            raise ExecutionError("busy", "此执行已经在处理中")
        current = await self._runs.get(run.id)
        if current != run or run.status != "running":
            raise ExecutionError("stale", "执行已经变化或结束")
        self._active.add(run.id)
        deadline = time.monotonic() + timeout
        try:
            async with asyncio.timeout_at(deadline):
                return await self._loop(
                    run,
                    model,
                    owners,
                    persona,
                    deadline,
                    max_steps,
                    context,
                    yield_event,
                )
        except asyncio.CancelledError:
            await self._finish_failed(
                run,
                "cancelled",
                error_code="cancelled",
                error_message="本轮执行已取消",
            )
            raise
        except TimeoutError as exc:
            await self._finish_failed(
                run,
                "failed",
                error_code="deadline",
                error_message="本轮执行期限已到，已停止后续动作",
            )
            raise ExecutionError(
                "deadline", "本轮执行期限已到，已停止后续动作"
            ) from exc
        except ExecutionError as exc:
            await self._finish_failed(
                run,
                "failed",
                error_code=exc.code,
                error_message=str(exc),
            )
            raise
        except Exception:
            await self._finish_failed(
                run,
                "failed",
                error_code="unexpected",
                error_message="执行发生未预期错误，请查看执行时间线与日志",
            )
            raise
        finally:
            self._active.remove(run.id)

    async def _finish_failed(
        self,
        run: Run,
        outcome: Literal["failed", "cancelled"],
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """Report settlement failure without hiding the original execution failure."""
        self._warm.drop(run.channel_id)
        try:
            cleanup = asyncio.create_task(self._execution.tasks.cancel_run(run.id))
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    continue
            cleanup.result()
            await self._runs.finish(
                run.id,
                outcome,
                error_code=error_code,
                error_message=error_message,
            )
        except Exception:  # noqa: BLE001 - preserve the original execution failure.
            logger.error(
                "AI run {} could not record {}; recovery must inspect its facts",
                run.id,
                outcome,
            )

    @staticmethod
    def _can_steer(index: int, max_steps: int, deadline: float) -> bool:
        """Avoid claiming messages when no budget remains for another step."""
        return index + 1 < max_steps and time.monotonic() < deadline

    @staticmethod
    def _heuristic(context: PreparedContext | None) -> bool:
        """Report whether this run owns the process-local heuristic path."""
        return context is not None and context.snapshot.mode == "heuristic"

    def _warm_identity(
        self,
        run: Run,
        model: ModelRef,
        persona: str,
        capabilities: ModelCapabilities,
        snapshot: Snapshot,
        generation: GenerationConfig,
    ) -> WarmIdentity:
        """Bind a warm prefix to model, compatibility, tools and persona bytes."""
        compat = self._models.compat(model).model_dump(mode="json")
        tools = {
            "definitions": [
                item.model_dump(mode="json") for item in snapshot.definitions
            ],
            "schemas": [item.model_dump(mode="json") for item in snapshot.schemas],
        }
        return WarmIdentity(
            generation=run.context.generation,
            persona_version=run.context.persona_version
            or hashlib.sha256(persona.encode()).hexdigest(),
            prompt_version=PROMPT_VERSION,
            model=model,
            protocol=generation.protocol,
            compat=_warm_digest(compat),
            options=generation.identity,
            tools=_warm_digest(tools),
            reasoning_level=generation.reasoning_level,
            cache_retention=generation.cache_retention,
            session_id=_harness_session_id(run.channel_id),
            max_output_tokens=capabilities.max_output_tokens,
        )

    async def _restore_warm(  # noqa: C901 - bounded restore and routing path.
        self,
        run: Run,
        context: PreparedContext | None,
        cold: list[TranscriptMessage],
        identity: WarmIdentity,
    ) -> tuple[list[TranscriptMessage], bool, tuple[int, ...], tuple[WarmCard, ...]]:
        """Reuse a valid prefix and append tools, new cards, then new messages."""
        if not self._heuristic(context):
            return cold, False, (), ()
        session = self._warm.get(run.channel_id)
        if session is None or session.identity != identity:
            self._warm.drop(run.channel_id)
            return cold, False, (), ()
        if self._warm.expired(session) is not None:
            self._warm.drop(run.channel_id)
            return cold, False, (), ()
        try:
            for reference in session.sources:
                await self._messages.resolve(reference)
        except MessageError:
            self._warm.drop(run.channel_id)
            return cold, False, (), ()
        tail, omitted = await self._warm_messages(run, session)
        assert context is not None
        current_refs = {reference.id for reference in context.warm_history_sources}
        hits = tuple(
            dict.fromkeys(
                reference.id
                for card in session.cards
                if any(item.id in current_refs for item in card.refs)
                for reference in card.refs
                if reference.id in current_refs
            )
        )
        known = {reference.id for card in session.cards for reference in card.refs}
        visible = _visible_reference_ids(session.prefix) | _visible_reference_ids(tail)
        evidence: list[tuple[MessageRef, TranscriptMessage]] = []
        for reference in _history_tool_references(session.prefix, run.channel_id):
            if reference.id in known or reference.id in visible:
                continue
            try:
                message = await input_message(self, reference)
            except MessageError, ExecutionError:
                omitted = True
                continue
            known.add(reference.id)
            evidence.append((reference, message))
        evidence.sort(key=lambda item: (item[0].seq, item[0].id))
        evidence_cards = _evidence_cards(
            tuple(reference for reference, _ in evidence),
            tuple(message for _, message in evidence),
        )
        route = self._warm.route(hit=bool(hits), strong_anchor=context.strong_anchor)
        retrieved = (
            _route_cards(context, known) if route in {"expansion", "tangent"} else ()
        )
        new_cards = tuple(
            sorted(
                (*evidence_cards, *retrieved),
                key=lambda card: (card.refs[0].seq, card.refs[0].id),
            )
        )
        dynamic = Contexts.history_message(_card_messages(new_cards))
        memory = context_views.memory_message(context)
        if memory is not None and _memory_digest(context) != session.memory_digest:
            tail.append(memory)
        if omitted:
            tail.append(SystemMessage(content=(Text(text=CONTEXT_GAP),)))
        appended = [*dynamic, *tail]
        if session.tail_tokens + _message_tokens(appended) >= self._warm.tail_token_cap:
            self._warm.drop(run.channel_id)
            return cold, False, (), ()
        return [*session.prefix, *appended], True, hits, new_cards

    async def _warm_messages(
        self, run: Run, session: WarmSession
    ) -> tuple[list[TranscriptMessage], bool]:
        """Read the persisted conversation suffix after one warm prefix."""
        references = trigger_sources(run)
        ceiling = max(
            (reference.id for reference in references), default=session.through_id
        )
        page = await self._messages.history(
            run.channel_id, after=session.through_id, limit=WARM_TAIL_MESSAGES + 1
        )
        omitted = len(page) > WARM_TAIL_MESSAGES
        valid = [
            message
            for message in page[:WARM_TAIL_MESSAGES]
            if message.id <= ceiling and not message.cleared and not message.recalled
        ]
        tail: list[TranscriptMessage] = [
            await input_message(self, message.ref) for message in valid
        ]
        present = {message.id for message in valid}
        tail.extend(
            [
                await input_message(self, reference)
                for reference in references
                if reference.id > session.through_id and reference.id not in present
            ]
        )
        tail.extend(_task_messages(run.tasks))
        return tail, omitted

    async def _apply_frames(
        self,
        messages: list[TranscriptMessage],
        run: Run,
        channel: Channel,
        time_frame: Text | None,
        context: PreparedContext | None,
    ) -> None:
        """Attach volatile facts either to a source (session) or the absolute tail."""
        if self._heuristic(context):
            participant = await self._framing.participant_frame(messages, channel)
            interaction = await self._framing.interaction_frame(
                messages, channel, run.interactions
            )
            history = (
                history_status_frame(context.history_status)
                if context is not None
                else None
            )
            frames = tuple(
                frame
                for frame in (time_frame, participant, interaction, history)
                if frame is not None
            )
            replace_dynamic_frames(messages, frames)
            return
        if time_frame is not None:
            _attach_time_frame(messages, time_frame)
        _attach_participant_frame(
            messages, await self._framing.participant_frame(messages, channel)
        )
        _attach_interaction_frame(
            messages,
            await self._framing.interaction_frame(messages, channel, run.interactions),
        )

    def _through(self, run: Run, context: PreparedContext | None) -> tuple[int, int]:
        """Return the latest persisted source covered by one prompt prefix."""
        references = trigger_sources(run)
        ids = [reference.id for reference in references]
        seqs = [reference.seq for reference in references]
        if context is not None:
            ids.append(context.cursor_id)
            seqs.append(context.cursor_seq)
        return max(ids, default=0), max(seqs, default=0)

    def _commit_warm(  # noqa: PLR0913 - one run's prefix identity is explicit.
        self,
        run: Run,
        context: PreparedContext | None,
        identity: WarmIdentity | None,
        messages: list[TranscriptMessage],
        *,
        reused: bool,
        participated: bool,
        hit_ids: tuple[int, ...] = (),
        new_cards: tuple[WarmCard, ...] = (),
        request: GenerationRequest | None = None,
        generation: GenerationConfig | None = None,
    ) -> None:
        """Freeze a transform-validated transcript prefix or record one silent round."""
        if not self._heuristic(context) or identity is None:
            return
        prefix = strip_dynamic_frames(messages)
        if request is not None and generation is not None:
            try:
                prefix = list(
                    transform(
                        request.model_copy(update={"messages": tuple(prefix)}),
                        generation.protocol,
                        generation.model_id,
                    ).messages
                )
            except ModelError:
                logger.warning("启发式 WarmSession 前缀未通过 transcript 校验，已丢弃")
                self._warm.drop(run.channel_id)
                return
        previous = self._warm.get(run.channel_id) if reused else None
        appended = prefix[len(previous.prefix) :] if previous is not None else []
        tail_tokens = (
            previous.tail_tokens + _message_tokens(appended)
            if previous is not None
            else 0
        )
        memory_digest = _memory_digest(context)
        through_id, through_seq = self._through(run, context)
        if not reused:
            self._warm.freeze(
                run.channel_id,
                identity,
                prefix,
                through_id=through_id,
                through_seq=through_seq,
                cards=context.warm_cards if context is not None else (),
                sources=context.sources if context is not None else (),
                memory_digest=memory_digest,
            )
        elif new_cards:
            self._warm.extend_cards(run.channel_id, new_cards)
        self._warm.extend_sources(
            run.channel_id,
            (
                *(context.sources if context is not None else ()),
                *trigger_sources(run),
                *(reference for card in new_cards for reference in card.refs),
            ),
        )
        session = self._warm.note_end(
            run.channel_id,
            identity,
            spoke=participated,
            effective_progress=(
                participated
                or bool(new_cards)
                or bool(context is not None and context.strong_anchor)
            ),
            hit_ids=(
                *hit_ids,
                *(reference.id for card in new_cards for reference in card.refs),
            ),
        )
        if session is None:
            return
        self._warm.commit_tail(
            run.channel_id,
            prefix,
            through_id=through_id,
            through_seq=through_seq,
            tail_tokens=tail_tokens,
            memory_digest=memory_digest,
        )

    async def _trim_request_to_fit(
        self,
        run: Run,
        persona: str,
        context: PreparedContext | None,
        request: GenerationRequest,
        capabilities: ModelCapabilities,
        channel: Channel,
        background_results: tuple[BackgroundTaskResult, ...] = (),
    ) -> tuple[
        PreparedContext | None,
        list[TranscriptMessage],
        GenerationRequest,
        InputBudget | None,
    ]:
        """Fit initial optional context before the model has produced any results."""
        messages = list(request.messages)
        time_frame = next(
            (
                item
                for message in messages
                for item in message.content
                if isinstance(item, Text) and _is_time_frame_text(item)
            ),
            None,
        )
        budget = for_request(request, capabilities)
        while budget is not None and not budget.fits and context is not None:
            trimmed = (
                context_views.trim_memory(context)
                or context_views.trim_heuristic_history(context)
                or context_views.trim_heuristic_source(context, run.inputs)
            )
            if trimmed is None:
                break
            context = trimmed
            messages, _ = await inputs(self, run, persona, context)
            if background_results:
                messages.append(_background_task_frame(background_results))
            await self._apply_frames(messages, run, channel, time_frame, context)
            request = request.model_copy(update={"messages": tuple(messages)})
            budget = for_request(request, capabilities)
        return context, messages, request, budget

    async def _loop(  # noqa: C901, PLR0912, PLR0915 - turn sequencing.
        self,
        run: Run,
        model: ModelRef,
        owners: Callable[[], Collection[str]],
        persona: str,
        deadline: float,
        max_steps: int,
        context: PreparedContext | None,
        yield_event: asyncio.Event | None,
    ) -> Run:
        messages, prefix_length = await inputs(self, run, persona, context)
        capabilities = self._models.capabilities(model)
        generation = self._models.generation_config(model)
        compacted = False
        channel = await self._messages.get_channel(run.channel_id)
        if channel is None:
            raise ExecutionError("missing_channel", "执行所属会话不存在")
        corrected = False
        participated = False
        uncertain = False
        reads = ReadTracker()
        submitted_tools: dict[tuple[str, str], tuple[str, str]] | None = None
        remaining_steps = max_steps
        warm_identity: WarmIdentity | None = None
        warm_used = False
        warm_hit_ids: tuple[int, ...] = ()
        warm_new_cards: tuple[WarmCard, ...] = ()
        for index in range(remaining_steps):
            completed_tasks = (await self._tasks.ready_background_tasks(run.id))[
                :MAX_BACKGROUND_RESULTS_PER_STEP
            ]
            task_ids = tuple(task.task_id for task in completed_tasks)
            if completed_tasks:
                messages.append(_background_task_frame(completed_tasks))
                uncertain |= any(task.status == "unknown" for task in completed_tasks)
            latest_activity_ms = await self._valid(
                run, context.sources if context else ()
            )
            tool_owners = owners()
            if await self._tasks.background_tasks(run.id):
                tool_owners = (*tool_owners, "apeiria.background")
            snapshot = await self._tools.snapshot(tool_owners)
            if index == 0 and self._heuristic(context):
                warm_identity = self._warm_identity(
                    run, model, persona, capabilities, snapshot, generation
                )
                (
                    messages,
                    warm_used,
                    warm_hit_ids,
                    warm_new_cards,
                ) = await self._restore_warm(run, context, messages, warm_identity)
                if warm_used:
                    prefix_length = len(messages)
            time_frame = _time_frame_text(
                datetime.now().astimezone(), latest_activity_ms
            )
            await self._apply_frames(messages, run, channel, time_frame, context)
            visible_tools = {
                (item.owner, item.name): (item.wire_name, item.version)
                for item in snapshot.definitions
            }
            if submitted_tools is not None:
                change = tool_change_message(submitted_tools, visible_tools)
                if change is not None:
                    messages.append(change)
            request = GenerationRequest(
                model=model,
                messages=tuple(messages),
                tools=snapshot.schemas,
                caller="harness",
                purpose="reply",
                timeout=max(0.001, deadline - time.monotonic()),
                reasoning_level=generation.reasoning_level,
                cache_retention=generation.cache_retention,
                session_id=_harness_session_id(run.channel_id),
                compat=self._models.compat(model),
            )
            budget = for_request(request, capabilities)
            if budget is not None and budget.should_compact and not compacted:
                compacted = True
                replacement = await try_summarize(
                    self,
                    run,
                    model,
                    context,
                    messages,
                    prefix_length,
                    deadline,
                    capabilities,
                )
                if replacement is not None:
                    messages, prefix_length, context = replacement
                    await self._apply_frames(
                        messages, run, channel, time_frame, context
                    )
                    request = request.model_copy(update={"messages": tuple(messages)})
                    budget = for_request(request, capabilities)
            if index == 0 and not warm_used:
                context, messages, request, budget = await self._trim_request_to_fit(
                    run,
                    persona,
                    context,
                    request,
                    capabilities,
                    channel,
                    completed_tasks,
                )
            request, budget = bound_request(request, capabilities)
            step = await self._steps.start_step(
                run.id,
                request,
                tools=snapshot.definitions,
                sources=trigger_sources(run),
                interaction_sources=run.interactions,
                tool_tasks=task_ids,
                prompt_version=PROMPT_VERSION,
            )
            submitted_tools = visible_tools
            result = await self._generate(step, request, deadline)
            messages.append(result.message)
            calls = tuple(
                item for item in result.message.content if isinstance(item, ToolCall)
            )
            if result.finish != "complete":
                if calls:
                    await self._steps.reject_batch(step, "incomplete_generation")
                raise ExecutionError(
                    "incomplete_generation", "模型输出未完整结束，未执行工具"
                )
            if not calls:
                if corrected:
                    raise ExecutionError("missing_end_turn", "模型未按工具协议结束本轮")
                corrected = True
                messages.append(SystemMessage(content=(Text(text=CORRECTION),)))
                continue
            batch = await self._prepare(step, calls, snapshot, messages)
            if batch is None:
                continue
            source_ids = tuple(ref.id for ref in step.sources)
            reads.observe_background(await self._tasks.background_tasks(run.id))
            repetition = reads.check(batch.invocations, source_ids)
            if repetition != "allow":
                await self._steps.reject_batch(step, "repeated_tool_call")
                self._rejected(messages, calls, "repeated_tool_call")
                if repetition == "stop":
                    raise ExecutionError("tool_loop", "重复只读调用在纠偏后仍未改变")
                continue
            executed = await self._execution.execute(
                ExecutionScope(
                    run=run,
                    context_sources=context.sources if context else (),
                    delivery_source=trigger_sources(run)[-1],
                ),
                step,
                channel,
                batch,
                deadline,
                yield_event,
            )
            sent, uncertain_effect, forgotten = self._consume_batch(messages, executed)
            reads.observe(executed, source_ids)

            participated |= sent
            uncertain |= uncertain_effect
            if forgotten:
                self._warm.drop(run.channel_id)
                warm_used = False
                warm_identity = None
                warm_hit_ids = ()
                warm_new_cards = ()
                messages, context = await fence_after_memory_forget(
                    self,
                    run,
                    context,
                    messages,
                    uncertain=uncertain,
                )
                if uncertain:
                    update = _context_update(context, messages, 2, invalidate=True)
                    return await self._runs.finish(
                        run.id,
                        "failed",
                        context=update,
                        error_code="uncertain_effect",
                        error_message="记忆遗忘后，工具或发送结果仍未确认",
                    )
                continue
            if executed.ended:
                outcome = (
                    "failed" if uncertain else "finished" if participated else "silent"
                )
                if outcome == "failed":
                    self._warm.drop(run.channel_id)
                else:
                    self._commit_warm(
                        run,
                        context,
                        warm_identity,
                        messages,
                        reused=warm_used,
                        participated=participated,
                        hit_ids=warm_hit_ids,
                        new_cards=warm_new_cards,
                        request=request,
                        generation=generation,
                    )
                update = _context_update(context, messages, prefix_length)
                return await self._runs.finish(
                    run.id,
                    outcome,
                    context=update,
                    error_code="uncertain_effect" if outcome == "failed" else None,
                    error_message=(
                        "工具或回复发送结果未确认，执行按失败收束"
                        if outcome == "failed"
                        else None
                    ),
                )
            step_number = index + 1
            if (
                self._watchdog_model is not None
                and step_number % self._watchdog_interval_steps == 0
            ):
                decision = await self._supervise(
                    run,
                    step,
                    self._watchdog_model,
                    messages,
                    deadline,
                    yield_event,
                )
                if decision is not None and decision.disposition == "stop":
                    await self._execution.tasks.cancel_run(run.id)
                    raise ExecutionError("watchdog_stop", "运行期监督建议停止本轮")
                if decision is not None and decision.disposition == "correct":
                    messages.append(watchdog_correction(decision.guidance))
            if self._can_steer(index, remaining_steps, deadline):
                run, context = await steer(self, run, context, messages)
        self._warm.drop(run.channel_id)
        raise ExecutionError("step_limit", "本轮模型步骤已达上限，已停止后续动作")

    async def _supervise(
        self,
        run: Run,
        step: StepStarted,
        model: ModelRef,
        messages: list[TranscriptMessage],
        deadline: float,
        yield_event: asyncio.Event | None,
    ) -> Suggestion | None:
        """Evaluate current progress with a bounded no-tool model call."""
        observation = await observe(
            self._models,
            self._steps,
            step=step,
            model=model,
            messages=tuple(messages),
            deadline=deadline,
        )
        if observation is None:
            return None
        requested = observation.requested
        result = observation.result
        decision = observation.suggestion
        try:
            generation = await self._runs.context_generation(run.channel_id)
            pending = await self._runs.pending(run.channel_id, limit=1, ready=True)
            stale = (
                generation != run.context.generation
                or bool(pending)
                or (yield_event is not None and yield_event.is_set())
            )
            if not stale:
                await self._valid(run)
        except asyncio.CancelledError:
            await self._steps.observe_watchdog(
                requested,
                status="failed",
                disposition="none",
                result=result,
                code="cancelled",
            )
            raise
        if stale:
            await self._steps.observe_watchdog(
                requested,
                status="failed",
                disposition="none",
                result=result,
                code="stale_context",
            )
            return None
        await self._steps.observe_watchdog(
            requested,
            status="complete",
            disposition=decision.disposition,
            result=result,
            code="model_decision",
        )
        return decision

    @staticmethod
    def _consume_batch(
        messages: list[TranscriptMessage], executed: BatchResult
    ) -> tuple[bool, bool, tuple[str, ...]]:
        """Append paired tool results and summarize only the known effect states."""
        participated = False
        uncertain = False
        forgotten: list[str] = []
        for item in executed.executions:
            messages.append(
                ToolResultMessage(
                    tool_call_id=item.invocation.call_id,
                    tool_name=item.invocation.name,
                    content=(Text(text=item.content),),
                )
            )
            participated |= any(
                feedback.delivery == "sent" for feedback in item.output.feedback
            )
            uncertain |= item.output.unknown or any(
                feedback.delivery == "unknown" for feedback in item.output.feedback
            )
            if item.output.business == "ok":
                forgotten.extend(
                    identity
                    for effect in item.output.effects
                    if effect.get("kind") == "memory.erased"
                    and isinstance((identity := effect.get("identity")), str)
                )
        return participated, uncertain, tuple(dict.fromkeys(forgotten))

    async def compact_context(
        self,
        prepared: PreparedContext,
        boundary: MessageRef,
        model: ModelRef,
        *,
        limit_seconds: float = 300,
        summarize: bool = True,
    ) -> tuple[ContextTurn, GenerationRequest | None, GenerationResult | None]:
        """Summarize old turns and retain the prepared recent history by reference."""
        return await compact(
            self,
            prepared,
            boundary,
            model,
            limit_seconds=limit_seconds,
            summarize=summarize,
        )

    async def _prepare(
        self,
        step: StepStarted,
        calls: tuple[ToolCall, ...],
        snapshot: Snapshot,
        messages: list[TranscriptMessage],
    ) -> Batch | None:
        """Reject a whole invalid batch and pair its model-visible results."""
        try:
            batch = snapshot.prepare(calls)
        except ToolBatchError as exc:
            await self._steps.reject_batch(step, exc.code)
            if len({call.id for call in calls}) != len(calls):
                raise ExecutionError(
                    "duplicate_call_id", "模型返回重复工具调用标识"
                ) from exc
            self._rejected(messages, calls, exc.code)
            return None
        return batch

    async def _generate(
        self, step: StepStarted, request: GenerationRequest, deadline: float
    ) -> GenerationResult:
        """Keep accounting failure distinct from supplier failure and actual output."""
        try:
            result = await self._models.generate(request)
        except RecordError as exc:
            await self._steps.fail_step(
                step,
                exc.code,
                call_id=exc.call_id,
                result=exc.result,
            )
            raise
        except ModelError as exc:
            await self._steps.fail_step(step, exc.code, call_id=exc.call_id)
            raise
        except asyncio.CancelledError:
            code = "deadline" if time.monotonic() >= deadline else "cancelled"
            await self._steps.fail_step(step, code)
            raise
        await self._steps.finish_step(step, result)
        return result

    @staticmethod
    def _rejected(
        messages: list[TranscriptMessage], calls: tuple[ToolCall, ...], code: str
    ) -> None:
        """Pair every rejected tool call without disguising a tool result as a user."""
        value = ToolOutput(
            phase="not_started",
            error=ToolError(
                code=code,
                message=(
                    "本次只读调用与已有结果相同，请使用结果或提供新证据"
                    if code == "repeated_tool_call"
                    else "本批工具参数校验失败，全部未执行"
                ),
            ),
        ).model_dump_json()
        messages.extend(
            ToolResultMessage(
                tool_call_id=call.id,
                tool_name=call.name,
                content=(Text(text=value),),
                is_error=True,
            )
            for call in calls
        )
