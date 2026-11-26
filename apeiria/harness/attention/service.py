"""Own bounded attention admission using durable facts and fixed source batches."""

import asyncio
import time
from collections.abc import Callable
from contextvars import Context
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    AIContextRow,
    AIEventCheckpointRow,
    AIEventRow,
    AIInputRow,
    AIInteractionInputRow,
    AIRunRow,
)
from apeiria.harness.attention.settings import AttentionSettings, _configuration
from apeiria.harness.facts.eventlog.codec import decode
from apeiria.harness.facts.eventlog.store import _checkpoint, active_attention, append
from apeiria.harness.facts.materials import attention_age
from apeiria.harness.facts.runs.helpers import _assess, _input, _interaction_input
from apeiria.harness.personas.service import binding_current
from apeiria.harness.types import (
    AssessmentOutcome,
    AttentionPacing,
    AttentionPolicy,
    AttentionStarted,
    HarnessError,
    Input,
    InputsAssessed,
    Opportunity,
    PersonaBinding,
    PreparationChangedError,
)
from apeiria.lifecycle import drain
from apeiria.messaging import InteractionRef, Message, MessageRef, MessageService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def _opportunity(session: AsyncSession, row: AIEventRow) -> Opportunity:
    """Reconstruct one opportunity from its start and exact terminal facts."""
    event = decode(row)
    if not isinstance(event.fact, AttentionStarted):
        raise HarnessError("关注机会事实无效")
    value = Opportunity(
        channel_id=event.channel_id,
        started=event.fact,
        started_at_ms=event.created_at_ms,
    )
    closed = await session.scalar(
        select(AIEventRow).where(
            AIEventRow.channel_id == event.channel_id,
            AIEventRow.key == f"assessment:{event.fact.assessment_id}",
        )
    )
    if closed is None:
        return value
    result = decode(closed)
    if not isinstance(result.fact, InputsAssessed) or (
        result.fact.inputs != event.fact.inputs
        or result.fact.interactions != event.fact.interactions
        or result.fact.generation != event.fact.generation
    ):
        raise HarnessError("关注机会终态与原始批次不一致")
    retention = result.created_at_ms
    if result.fact.outcome == "interrupted" and result.fact.code == "recovery":
        retention = await attention_age(
            session, event.channel_id, event.fact.assessment_id, result.seq
        )
    return value.model_copy(
        update={
            "outcome": result.fact.outcome,
            "ended_at_ms": result.created_at_ms,
            "retention_at_ms": retention,
        }
    )


async def _prior(
    session: AsyncSession, channel_id: int, assessment_id: str
) -> Opportunity | InputsAssessed | None:
    """Read a prior reservation or rule decision without spending attention again."""
    row = await session.scalar(
        select(AIEventRow).where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.key == f"attention:{assessment_id}",
        )
    )
    if row is not None:
        return await _opportunity(session, row)
    row = await session.scalar(
        select(AIEventRow).where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.key == f"assessment:{assessment_id}",
        )
    )
    if row is None:
        return None
    event = decode(row)
    if not isinstance(event.fact, InputsAssessed):
        raise HarnessError("参与判断终态索引无效")
    return event.fact


async def _latest(session: AsyncSession, channel_id: int) -> AttentionPacing | None:
    """Read the latest charge or its scalar checkpoint after event compaction."""
    checkpoint_row = await session.get(AIEventCheckpointRow, channel_id)
    checkpoint = _checkpoint(checkpoint_row) if checkpoint_row is not None else None
    row = await session.scalar(
        select(AIEventRow)
        .where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.payload["kind"].as_string() == "attention.started",
            AIEventRow.seq > (checkpoint.through_seq if checkpoint else 0),
        )
        .order_by(AIEventRow.seq.desc())
        .limit(1)
    )
    if row is None:
        return checkpoint.pacing if checkpoint is not None else None
    fact = decode(row).fact
    if not isinstance(fact, AttentionStarted):
        raise HarnessError("关注额度索引与事实不一致")
    return AttentionPacing(
        balance=fact.balance,
        capacity=fact.capacity,
        refilled_at_ms=fact.refilled_at_ms,
        refill_interval_ms=fact.refill_interval_ms,
    )


async def _last_sent(session: AsyncSession, channel_id: int) -> int | None:
    """Use first confirmation per outbound, excluding later history observations."""
    checkpoint = await session.get(AIEventCheckpointRow, channel_id)
    checkpoint_value = _checkpoint(checkpoint) if checkpoint is not None else None
    after = checkpoint_value.through_seq if checkpoint_value is not None else 0
    first_sent = (
        select(func.min(AIEventRow.id))
        .where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.seq > after,
            AIEventRow.payload["kind"].as_string() == "delivery.observed",
            AIEventRow.payload["status"].as_string() == "sent",
        )
        .group_by(AIEventRow.payload["outbound_id"].as_string())
        .correlate(None)
    )
    latest = await session.scalar(
        select(func.max(AIEventRow.created_at_ms)).where(AIEventRow.id.in_(first_sent))
    )
    prior = checkpoint_value.last_sent_at_ms if checkpoint_value is not None else None
    return max((value for value in (prior, latest) if value is not None), default=None)


def _same_request(
    prior: Opportunity | InputsAssessed,
    proposal: InputsAssessed,
    policy: AttentionPolicy,
    persona: PersonaBinding | None,
) -> None:
    """Reject an ID reused for different sources, context or pacing policy."""
    original = prior.started if isinstance(prior, Opportunity) else prior
    if (
        original.inputs != proposal.inputs
        or original.interactions != proposal.interactions
        or original.generation != proposal.generation
        or (
            isinstance(original, AttentionStarted)
            and (original.defaults != policy or original.persona != persona)
        )
    ):
        raise HarnessError("关注机会标识对应的请求已改变")


@dataclass(frozen=True)
class _Budget:
    """Keep a computed charge separate from the fact that commits it."""

    balance: float
    refilled_at_ms: int
    refill_interval_ms: int
    charged: bool
    reason: str | None


def _pace(
    policy: AttentionPolicy,
    sources: tuple[tuple[Input, Message], ...],
    previous: AttentionPacing | None,
    now: int,
    last_sent: int | None,
    *,
    addressed: bool = False,
    participants: tuple[str, ...] = (),
) -> _Budget:
    """Refill by elapsed time and bounded participant activity, never message count."""
    addressed = addressed or any(value.cue == "addressed" for value, _ in sources)
    participant_count = len(
        {message.sender for _, message in sources} | set(participants)
    )
    activity = 1 + 0.15 * min(3, max(0, participant_count - 1))
    period = max(
        1,
        round(
            min(
                86_400_000,
                policy.refill_seconds * 1000 / (policy.talkativeness or 1) / activity,
            )
        ),
    )
    balance = float(policy.capacity)
    point = now
    if previous is not None:
        point = max(now, previous.refilled_at_ms)
        balance = min(
            policy.capacity,
            previous.balance + max(0, now - previous.refilled_at_ms) / period,
        )
    reason = None
    if not addressed:
        if not policy.proactive:
            reason = "proactive_disabled"
        elif not policy.talkativeness:
            reason = "zero_attention"
        elif (
            last_sent is not None
            and max(0, now - last_sent) < policy.reply_cooldown_seconds * 1000
        ):
            reason = "reply_cooldown"
        elif balance < 1:
            reason = "attention_quota"
    if (
        reason is None
        and previous is not None
        and max(0, now - previous.refilled_at_ms)
        < policy.minimum_interval_seconds * 1000
    ):
        reason = "attention_interval"
    charged = not addressed
    return _Budget(
        balance=balance - int(charged) if reason is None else balance,
        refilled_at_ms=point,
        refill_interval_ms=period,
        charged=charged,
        reason=reason,
    )


class Attention:
    """Reserve at most one opportunity per channel without starting model resources."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: MessageService,
        *,
        clock: Callable[[], int] | None = None,
    ) -> None:
        """Bind existing persistence and an optional deterministic millisecond clock."""
        self._gate = gate
        self._messages = messages
        self._clock = clock or (lambda: time.time_ns() // 1_000_000)
        self.settings = AttentionSettings(gate, messages)

    async def last_sent(self, channel_id: int) -> int | None:
        """Read confirmed expression time without counting silence or model output."""
        async with self._gate.read() as session:
            return await _last_sent(session, channel_id)

    async def active(self, channel_id: int) -> Opportunity | None:
        """Read an unsettled reservation without adopting or repeating its request."""
        async with self._gate.read() as session:
            return await active_attention(session, channel_id)

    async def begin(
        self,
        assessment_id: str,
        inputs: tuple[MessageRef, ...],
        generation: int,
        policy: AttentionPolicy,
        *,
        persona: PersonaBinding | None = None,
        interactions: tuple[InteractionRef, ...] = (),
    ) -> Opportunity | InputsAssessed:
        """Publish one charge or one rule disposition before any model request."""
        task = asyncio.create_task(
            self._begin(
                assessment_id, inputs, generation, policy, persona, interactions
            ),
            context=Context(),
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            result = await drain(task)
            if isinstance(result, Opportunity) and result.outcome == "checking":
                cleanup = asyncio.create_task(
                    self._interrupt(result), context=Context()
                )
                await drain(cleanup)
            raise

    async def _interrupt(self, opportunity: Opportunity) -> None:
        """Close this reservation only if another caller has not settled it already."""
        await self._settle(opportunity, "interrupted", "cancelled")

    async def settle(
        self, opportunity: Opportunity, outcome: AssessmentOutcome, *, code: str
    ) -> Opportunity:
        """Close an owned opportunity without overriding a competing terminal fact."""
        task = asyncio.create_task(
            self._settle(opportunity, outcome, code), context=Context()
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await drain(task)
            raise

    async def _settle(
        self, opportunity: Opportunity, outcome: AssessmentOutcome, code: str
    ) -> Opportunity:
        """Resolve the actual reservation before applying its fixed disposition."""
        async with self._gate.write() as session:
            current = await _prior(
                session, opportunity.channel_id, opportunity.started.assessment_id
            )
            if (
                not isinstance(current, Opportunity)
                or current.started != opportunity.started
            ):
                raise PreparationChangedError("关注机会已改变或不存在")
            if current.outcome != "checking":
                return current
            if outcome == "proceed" and not await binding_current(
                session, current.channel_id, current.started.persona
            ):
                outcome, code = "superseded", "persona_changed"
            await _assess(
                session,
                InputsAssessed(
                    assessment_id=current.started.assessment_id,
                    inputs=current.started.inputs,
                    interactions=current.started.interactions,
                    generation=current.started.generation,
                    outcome=outcome,
                    code=code,
                ),
            )
            result = await _prior(
                session, current.channel_id, current.started.assessment_id
            )
            assert isinstance(result, Opportunity)
            return result

    async def _begin(  # noqa: C901, PLR0915 - validate both durable trigger owners in one reservation.
        self,
        assessment_id: str,
        inputs: tuple[MessageRef, ...],
        generation: int,
        policy: AttentionPolicy,
        persona: PersonaBinding | None,
        interactions: tuple[InteractionRef, ...],
    ) -> Opportunity | InputsAssessed:
        """Finish one owned source check and serialized reservation transaction."""
        proposal = InputsAssessed(
            assessment_id=assessment_id,
            inputs=inputs,
            interactions=interactions,
            generation=generation,
            outcome="proceed",
            code="attention",
        )
        inputs = proposal.inputs
        interactions = proposal.interactions
        generation = proposal.generation
        channel_id = (*inputs, *interactions)[0].channel_id
        messages = tuple([await self._messages.resolve(ref) for ref in inputs])
        if any(
            message.channel_id != channel_id
            or message.direction != "in"
            or message.sender_kind != "user"
            or message.origin.kind not in {"human", "unknown"}
            for message in messages
        ):
            raise HarnessError("关注机会必须来自当前会话有效用户输入")
        interaction_values = tuple(
            [await self._messages.resolve_interaction(ref) for ref in interactions]
        )
        channel = await self._messages.get_channel(channel_id)
        if channel is None or any(
            item.kind != "poke"
            or item.source != "event"
            or item.target_user != channel.bot
            or item.actor == channel.bot
            for item in interaction_values
        ):
            reason = "关注机会必须来自指向当前 Bot 的用户互动"
            raise HarnessError(reason)
        async with self._gate.write() as session:
            existing = await _prior(session, channel_id, assessment_id)
            if existing is not None:
                _same_request(existing, proposal, policy, persona)
                return existing
            if not await binding_current(session, channel_id, persona):
                raise PreparationChangedError("关注准备期间人格已改变")
            if await active_attention(session, channel_id) is not None:
                raise PreparationChangedError("会话已有未结算关注机会")
            context = await session.get(AIContextRow, channel_id)
            if generation != (context.generation if context else 0):
                raise PreparationChangedError("关注机会的会话代次已改变")
            rows = {
                row.message_id: row
                for row in await session.scalars(
                    select(AIInputRow).where(
                        AIInputRow.channel_id == channel_id,
                        AIInputRow.message_id.in_([ref.id for ref in inputs]),
                    )
                )
            }
            if len(rows) != len(inputs) or any(
                _input(rows[ref.id]).reference != ref
                or rows[ref.id].status != "pending"
                or rows[ref.id].ready
                for ref in inputs
            ):
                raise PreparationChangedError("关注输入已经处理或放行")
            interaction_rows = {
                row.interaction_id: row
                for row in await session.scalars(
                    select(AIInteractionInputRow).where(
                        AIInteractionInputRow.channel_id == channel_id,
                        AIInteractionInputRow.interaction_id.in_(
                            [ref.id for ref in interactions]
                        ),
                    )
                )
            }
            if len(interaction_rows) != len(interactions) or any(
                _interaction_input(interaction_rows[ref.id]).reference != ref
                or interaction_rows[ref.id].status != "pending"
                or interaction_rows[ref.id].ready
                for ref in interactions
            ):
                raise PreparationChangedError("关注互动已经处理或放行")
            active = await session.scalar(
                select(AIRunRow.id)
                .where(AIRunRow.channel_id == channel_id, AIRunRow.status == "running")
                .limit(1)
            )
            if active is not None:
                raise PreparationChangedError("正式执行期间不启动参与判断")
            ready = await session.scalar(
                select(AIInputRow.id)
                .where(
                    AIInputRow.channel_id == channel_id,
                    AIInputRow.status == "pending",
                    AIInputRow.ready.is_(True),
                )
                .limit(1)
            )
            ready_interaction = await session.scalar(
                select(AIInteractionInputRow.interaction_id)
                .where(
                    AIInteractionInputRow.channel_id == channel_id,
                    AIInteractionInputRow.status == "pending",
                    AIInteractionInputRow.ready.is_(True),
                )
                .limit(1)
            )
            if ready is not None or ready_interaction is not None:
                result = proposal.model_copy(
                    update={"outcome": "superseded", "code": "formal_pending"}
                )
                await _assess(session, result)
                return result
            configuration = await _configuration(session, channel_id)
            defaults = policy
            policy = configuration.overrides.apply(defaults)
            previous = await _latest(session, channel_id)
            sent_at = await _last_sent(session, channel_id)
            now = self._clock()
            budget = _pace(
                policy,
                tuple(
                    (_input(rows[ref.id]), message)
                    for ref, message in zip(inputs, messages, strict=True)
                ),
                previous,
                now,
                sent_at,
                addressed=bool(interactions),
                participants=tuple(item.actor for item in interaction_values),
            )
            if budget.reason is not None:
                result = proposal.model_copy(
                    update={
                        "outcome": "filtered"
                        if budget.reason == "proactive_disabled"
                        else "paced",
                        "code": budget.reason,
                    }
                )
                await _assess(session, result)
                return result
            fact = AttentionStarted(
                assessment_id=assessment_id,
                inputs=inputs,
                interactions=interactions,
                generation=generation,
                capacity=policy.capacity,
                balance=budget.balance,
                refilled_at_ms=budget.refilled_at_ms,
                refill_interval_ms=budget.refill_interval_ms,
                charged=budget.charged,
                policy=policy,
                defaults=defaults,
                policy_revision=configuration.revision,
                persona=persona,
            )
            event = await append(
                session,
                channel_id,
                f"attention:{assessment_id}",
                fact,
                created_at_ms=now,
            )
            return Opportunity(
                channel_id=channel_id, started=fact, started_at_ms=event.created_at_ms
            )
