"""Own durable input admission, atomic run claims and terminal transitions."""

from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from sqlalchemy import select

from apeiria.db.models import (
    AIContextRow,
    AIEventRow,
    AIInputRow,
    AIInteractionInputRow,
    AIRunRow,
)
from apeiria.harness.facts.eventlog import (
    active_attention,
    append,
    decode,
)
from apeiria.harness.facts.materials import (
    attention_age,
    attention_owner,
    expire,
)
from apeiria.harness.personas.service import binding_current
from apeiria.harness.types import (
    JUDGMENT_FAIL_OPEN_CODES,
    AttentionStarted,
    ContextChanged,
    ContextTurn,
    ConversationContext,
    HarnessError,
    Input,
    InputsAssessed,
    InputsInvalidated,
    InteractionInput,
    JudgmentObserved,
    PersonaBinding,
    PreparationChangedError,
    PreparedContext,
    Run,
    RunContext,
)
from apeiria.messaging import MessageRef
from apeiria.models import GenerationRequest, GenerationResult, Text, ToolCall

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _input(row: AIInputRow) -> Input:
    """Detach a current input projection without exposing its ORM identity."""
    return Input.model_validate(
        {
            "reference": MessageRef(
                id=row.message_id, channel_id=row.channel_id, seq=row.seq
            ),
            "status": row.status,
            "run_id": row.run_id,
            "accepted_seq": row.accepted_seq,
            "cue": row.cue,
            "ready": row.ready,
            "assessment_id": row.assessment_id,
            "prefix": row.prefix,
        }
    )


def _run(row: AIRunRow) -> Run:
    """Detach a run projection with its actual claimed references."""
    return Run.model_validate(
        {
            "id": row.id,
            "channel_id": row.channel_id,
            "context": row.context,
            "inputs": row.inputs,
            "interactions": row.interactions,
            "tasks": row.tasks,
            "status": row.status,
            "started_at_ms": row.started_at_ms,
            "ended_at_ms": row.ended_at_ms,
            "retention_at_ms": row.retention_at_ms,
        }
    )


def _interaction_input(row: AIInteractionInputRow) -> InteractionInput:
    """Detach one interaction-trigger projection without inventing a message ref."""
    return InteractionInput.model_validate(
        {
            "reference": {
                "id": row.interaction_id,
                "channel_id": row.channel_id,
            },
            "status": row.status,
            "run_id": row.run_id,
            "accepted_seq": row.accepted_seq,
            "assessment_id": row.assessment_id,
            "ready": row.ready,
        }
    )


def _context_matches(snapshot: ConversationContext, row: AIContextRow | None) -> bool:
    """Compare the caller's context checkpoint with the current projection."""
    if row is None:
        empty = ConversationContext(channel_id=snapshot.channel_id)
        return snapshot.model_dump() == empty.model_dump()
    return (
        snapshot.generation == row.generation
        and snapshot.revision == row.revision
        and snapshot.mode == row.mode
        and len(snapshot.turns) == row.turn_count
        and snapshot.cursor_id == row.cursor_id
        and snapshot.cursor_seq == row.cursor_seq
        and snapshot.persona_id == row.persona_id
        and snapshot.discard_before_seq == row.discard_before_seq
    )


def _run_context_matches(context: RunContext, row: AIContextRow | None) -> bool:
    """Compare one prepared run checkpoint with the stored context projection."""
    return (
        context.generation == (row.generation if row is not None else 0)
        and context.context_revision == (row.revision if row is not None else 0)
        and context.mode == (row.mode if row is not None else "session")
        and context.context_turn_count == (row.turn_count if row is not None else 0)
        and context.cursor_id == (row.cursor_id if row is not None else 0)
        and context.cursor_seq == (row.cursor_seq if row is not None else 0)
        and context.discard_before_seq
        == (row.discard_before_seq if row is not None else 0)
        and context.persona_binding == (row.persona_id if row is not None else None)
    )


def _valid_compaction_request(
    request: GenerationRequest, result: GenerationResult
) -> bool:
    """Accept only complete, nonempty assistant summaries without tool calls."""
    return (
        request.purpose == "context_summary"
        and not request.tools
        and result.finish == "complete"
        and result.message.role == "assistant"
        and any(
            isinstance(item, Text) and item.text.strip()
            for item in result.message.content
        )
        and not any(isinstance(item, ToolCall) for item in result.message.content)
    )


def _valid_compaction_sources(
    prepared: PreparedContext, boundary: MessageRef, turn: ContextTurn
) -> bool:
    """Keep only a valid prior prefix and preserve all of its source identities."""
    sources = turn.sources
    previous_sources = {
        source.id for prior in prepared.turns for source in prior.sources
    }
    return (
        prepared.turn_refs == prepared.snapshot.turns[: len(prepared.turn_refs)]
        and len({source.id for source in sources}) == len(sources)
        and all(source.channel_id == prepared.snapshot.channel_id for source in sources)
        and boundary in sources
        and previous_sources.issubset({source.id for source in sources})
        and all(
            not (source.id > prepared.cursor_id or source.seq > prepared.cursor_seq)
            or source in prepared.represented
            for source in sources
        )
    )


def _changed_context(
    snapshot: ConversationContext,
    boundary: MessageRef,
    *,
    reason: Literal["reset", "persona", "mode"],
    persona_id: str | None,
    mode: Literal["session", "heuristic"] | None = None,
) -> ContextChanged:
    """Build the next context generation with its explicit control boundary."""
    cursor_id = max(snapshot.cursor_id, boundary.id)
    cursor_seq = max(snapshot.cursor_seq, boundary.seq)
    return ContextChanged(
        reason=reason,
        mode=mode if reason == "mode" and mode is not None else snapshot.mode,
        generation=snapshot.generation + 1,
        revision=snapshot.revision + 1,
        boundary=boundary,
        cursor_id=cursor_id,
        cursor_seq=cursor_seq,
        persona_id=persona_id,
        discard_before_seq=(
            cursor_seq if reason == "reset" else snapshot.discard_before_seq
        ),
    )


async def _verify_judgment(
    session: AsyncSession,
    channel_id: int,
    fact: InputsAssessed,
    persona: PersonaBinding | None,
) -> None:
    """Require current instructions and a retained decision before releasing input."""
    if fact.outcome == "proceed" and not await binding_current(
        session, channel_id, persona
    ):
        raise PreparationChangedError("参与判断的人格已改变，不能放行")
    if fact.outcome not in {"proceed", "declined"}:
        return
    requested = await session.scalar(
        select(AIEventRow.id).where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.key == f"judgment:{fact.assessment_id}:request",
        )
    )
    if requested is None:
        return
    row = await session.scalar(
        select(AIEventRow).where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.key == f"judgment:{fact.assessment_id}:observed",
        )
    )
    observed = decode(row).fact if row is not None else None
    allowed = (
        isinstance(observed, JudgmentObserved)
        and (
            (
                fact.outcome == "proceed"
                and (
                    (observed.status == "complete" and observed.decision is True)
                    or (
                        observed.status == "failed"
                        and observed.code in JUDGMENT_FAIL_OPEN_CODES
                    )
                )
            )
            or (
                fact.outcome == "declined"
                and observed.status == "complete"
                and observed.decision is False
            )
        )
        and observed.disposition == fact.outcome
    )
    if not allowed:
        raise HarnessError("参与判断尚无一致的持久决定，不能放行或语义拒绝")


async def _expire_assessment(
    session: AsyncSession,
    channel_id: int,
    fact: InputsAssessed,
    event_seq: int,
    ended_at_ms: int,
) -> None:
    """Keep recovery age independent from its later terminal confirmation time."""
    retention = ended_at_ms
    if fact.outcome == "interrupted" and fact.code == "recovery":
        retention = await attention_age(
            session, channel_id, fact.assessment_id, event_seq
        )
    await expire(
        session,
        attention_owner(channel_id, fact.assessment_id),
        retention,
        owner_kind="attention",
    )


async def _assess(session: AsyncSession, fact: InputsAssessed) -> tuple[Input, ...]:  # noqa: C901 - commit both durable trigger projections atomically.
    """Publish a fixed participation disposition inside its owner transaction."""
    references = (*fact.inputs, *fact.interactions)
    channel_id = references[0].channel_id
    ids = {reference.id for reference in fact.inputs}
    interaction_ids = {reference.id for reference in fact.interactions}
    key = f"assessment:{fact.assessment_id}"
    existing = await session.scalar(
        select(AIEventRow).where(
            AIEventRow.channel_id == channel_id, AIEventRow.key == key
        )
    )
    rows = {
        row.message_id: row
        for row in await session.scalars(
            select(AIInputRow).where(
                AIInputRow.channel_id == channel_id,
                AIInputRow.message_id.in_(ids),
            )
        )
    }
    interaction_rows = {
        row.interaction_id: row
        for row in await session.scalars(
            select(AIInteractionInputRow).where(
                AIInteractionInputRow.channel_id == channel_id,
                AIInteractionInputRow.interaction_id.in_(interaction_ids),
            )
        )
    }
    if set(rows) != ids or any(
        _input(rows[ref.id]).reference != ref for ref in fact.inputs
    ):
        reason = "参与判断缺少对应的已接纳输入"
        raise HarnessError(reason)
    if set(interaction_rows) != interaction_ids or any(
        _interaction_input(interaction_rows[ref.id]).reference != ref
        for ref in fact.interactions
    ):
        reason = "参与判断缺少对应的已接纳互动"
        raise HarnessError(reason)
    attending = None
    if existing is None:
        attending = await active_attention(session, channel_id)
        if attending is not None and (
            attending.started.assessment_id != fact.assessment_id
            or attending.started.inputs != fact.inputs
            or attending.started.interactions != fact.interactions
        ):
            raise PreparationChangedError("在途关注机会必须先结算原批次")
        context = await session.get(AIContextRow, channel_id)
        generation = context.generation if context is not None else 0
        if fact.generation != generation:
            reason = "参与判断期间会话已改变"
            raise PreparationChangedError(reason)
        if any(row.status != "pending" or row.ready for row in rows.values()):
            reason = "参与判断输入已经处理或放行"
            raise PreparationChangedError(reason)
        if any(
            row.status != "pending" or row.ready for row in interaction_rows.values()
        ):
            reason = "参与判断互动已经处理或放行"
            raise PreparationChangedError(reason)
        await _verify_judgment(
            session, channel_id, fact, attending.started.persona if attending else None
        )
    event = await append(session, channel_id, key, fact)
    if existing is None:
        for row in rows.values():
            row.assessment_id = fact.assessment_id
            row.ready = fact.outcome == "proceed"
            row.status = "pending" if row.ready else "settled"
        for row in interaction_rows.values():
            row.assessment_id = fact.assessment_id
            row.ready = fact.outcome == "proceed"
            row.status = "pending" if row.ready else "settled"
        if attending is not None:
            await _expire_assessment(
                session, channel_id, fact, event.seq, event.created_at_ms
            )
    return tuple(_input(rows[reference.id]) for reference in fact.inputs)


async def _release_supplements(
    session: AsyncSession, rows: list[AIInputRow], generation: int
) -> None:
    """Release pending supplements only under an already authorized formal entry."""
    inputs = tuple(_input(row).reference for row in rows if not row.ready)
    if inputs:
        await _assess(
            session,
            InputsAssessed(
                assessment_id=uuid4().hex,
                inputs=inputs,
                generation=generation,
                outcome="proceed",
                code="formal_supplement",
            ),
        )


async def _invalidate_approval(
    session: AsyncSession, channel_id: int, opportunity: AttentionStarted
) -> None:
    """Settle every unused trigger from one obsolete approval atomically."""
    rows = list(
        await session.scalars(
            select(AIInputRow)
            .where(
                AIInputRow.channel_id == channel_id,
                AIInputRow.assessment_id == opportunity.assessment_id,
                AIInputRow.status == "pending",
                AIInputRow.ready.is_(True),
            )
            .order_by(AIInputRow.accepted_seq)
        )
    )
    refs = tuple(_input(row).reference for row in rows)
    interactions = list(
        await session.scalars(
            select(AIInteractionInputRow)
            .where(
                AIInteractionInputRow.channel_id == channel_id,
                AIInteractionInputRow.assessment_id == opportunity.assessment_id,
                AIInteractionInputRow.status == "pending",
                AIInteractionInputRow.ready.is_(True),
            )
            .order_by(AIInteractionInputRow.accepted_seq)
        )
    )
    interaction_refs = tuple(_interaction_input(row).reference for row in interactions)
    if (
        (not refs and not interaction_refs)
        or not set(refs).issubset(opportunity.inputs)
        or not set(interaction_refs).issubset(opportunity.interactions)
    ):
        raise HarnessError("过期判断的待处理触发与来源事实不一致")
    await append(
        session,
        channel_id,
        f"assessment:{opportunity.assessment_id}:invalidate",
        InputsInvalidated(
            assessment_id=opportunity.assessment_id,
            inputs=refs,
            interactions=interaction_refs,
        ),
    )
    for row in rows:
        row.status, row.ready = "settled", False
    for row in interactions:
        row.status, row.ready = "settled", False


async def _check_approvals(
    session: AsyncSession,
    channel_id: int,
    rows: list[AIInputRow],
    context: RunContext,
    *,
    steering: bool,
    interaction_rows: list[AIInteractionInputRow] | None = None,
) -> bool:
    """Resolve approval provenance and withdraw obsolete grants exactly once."""
    keys = {
        f"attention:{row.assessment_id}"
        for row in (*rows, *(interaction_rows or []))
        if row.assessment_id
    }
    if not keys:
        return False
    facts = await session.scalars(
        select(AIEventRow).where(
            AIEventRow.channel_id == channel_id, AIEventRow.key.in_(keys)
        )
    )
    invalidated = False
    for row in facts:
        opportunity = decode(row).fact
        if not isinstance(opportunity, AttentionStarted):
            raise HarnessError("输入处分关联的关注事实无效")
        binding = opportunity.persona
        if binding is None:
            continue
        expired = (
            not binding.matches(context)
            if steering
            else not await binding_current(session, channel_id, binding)
        )
        if expired:
            await _invalidate_approval(session, channel_id, opportunity)
            invalidated = True
        elif not binding.matches(context):
            raise PreparationChangedError("正式准备与参与判断的人格快照不一致")
    return invalidated


async def _claimable_inputs(
    session: AsyncSession,
    channel_id: int,
    context: RunContext,
    limit: int,
    *,
    steering: bool = False,
) -> list[AIInputRow]:
    """Refill a bounded claim page after durably withdrawing obsolete approvals."""
    while True:
        query = (
            select(AIInputRow)
            .where(
                AIInputRow.channel_id == channel_id,
                AIInputRow.status == "pending",
            )
            .order_by(AIInputRow.accepted_seq)
            .limit(limit)
        )
        if not steering:
            query = query.where(AIInputRow.ready.is_(True))
        rows = list(await session.scalars(query))
        if not await _check_approvals(
            session, channel_id, rows, context, steering=steering
        ):
            return rows


async def _pending_candidates(
    session: AsyncSession,
    channel_id: int,
    context: RunContext,
    limit: int,
    *,
    include_inputs: bool,
    include_interactions: bool,
) -> tuple[list[AIInputRow], list[AIInteractionInputRow]]:
    """Read the current claimable inputs and interactions for one channel."""
    rows = (
        await _claimable_inputs(session, channel_id, context, limit)
        if include_inputs
        else []
    )
    interaction_rows = (
        list(
            await session.scalars(
                select(AIInteractionInputRow)
                .where(
                    AIInteractionInputRow.channel_id == channel_id,
                    AIInteractionInputRow.status == "pending",
                    AIInteractionInputRow.ready.is_(True),
                )
                .order_by(AIInteractionInputRow.accepted_seq)
                .limit(limit)
            )
        )
        if include_interactions
        else []
    )
    return rows, interaction_rows
