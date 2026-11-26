"""Own durable input admission, atomic run claims and terminal transitions."""

from typing import TYPE_CHECKING

from sqlalchemy import select

from apeiria.db.models import (
    AIAdmissionRow,
    AIContextRow,
    AIContextTurnRow,
    AIEventRow,
    AIInputRow,
)
from apeiria.harness.facts.eventlog import (
    append,
)
from apeiria.harness.facts.materials import (
    release_context,
)
from apeiria.harness.facts.observations import reduce_terminal
from apeiria.harness.types import (
    ContextChanged,
    ConversationContext,
    Run,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def _settle_reset_inputs(
    session: AsyncSession, channel_id: int, discard_before_seq: int
) -> None:
    """Settle accepted inputs that fall inside a committed reset boundary."""
    rows = await session.scalars(
        select(AIInputRow).where(
            AIInputRow.channel_id == channel_id,
            AIInputRow.status == "pending",
            AIInputRow.seq <= discard_before_seq,
        )
    )
    for row in rows:
        row.status = "settled"


async def _write_context_change(
    session: AsyncSession, snapshot: ConversationContext, fact: ContextChanged
) -> None:
    """Publish a control fact and replace derived turns in the same transaction."""
    await append(
        session,
        snapshot.channel_id,
        f"context:{snapshot.channel_id}:{fact.revision}",
        fact,
    )
    turns = await session.scalars(
        select(AIContextTurnRow).where(
            AIContextTurnRow.channel_id == snapshot.channel_id
        )
    )
    for turn in turns:
        await session.delete(turn)
    await release_context(session, snapshot.channel_id, ())
    row = await session.get(AIContextRow, snapshot.channel_id)
    if row is None:
        row = AIContextRow(channel_id=snapshot.channel_id)
        session.add(row)
    row.mode = fact.mode
    row.generation = fact.generation
    row.revision = fact.revision
    row.cursor_id = fact.cursor_id
    row.cursor_seq = fact.cursor_seq
    row.persona_id = fact.persona_id
    row.discard_before_seq = fact.discard_before_seq
    row.turn_count = 0
    row.represented = []
    row.outbound_ids = []
    if fact.reason == "reset":
        await _settle_reset_inputs(
            session, snapshot.channel_id, fact.discard_before_seq
        )


async def _restore_context(
    session: AsyncSession, channel_id: int, context: ConversationContext | None
) -> None:
    """Rebuild the active context projection and its explicit content holds."""
    rows = await session.scalars(
        select(AIContextTurnRow).where(AIContextTurnRow.channel_id == channel_id)
    )
    for row in rows:
        await session.delete(row)
    projection = await session.get(AIContextRow, channel_id)
    if context is None:
        if projection is not None:
            await session.delete(projection)
        await release_context(session, channel_id, ())
        return
    if projection is None:
        projection = AIContextRow(channel_id=channel_id)
        session.add(projection)
    projection.mode = context.mode
    projection.generation = context.generation
    projection.revision = context.revision
    projection.cursor_id = context.cursor_id
    projection.cursor_seq = context.cursor_seq
    projection.persona_id = context.persona_id
    projection.discard_before_seq = context.discard_before_seq
    projection.turn_count = len(context.turns)
    projection.represented = [
        ref.model_dump(mode="json") for ref in context.represented
    ]
    projection.outbound_ids = list(context.outbound_ids)
    await release_context(session, channel_id, context.turns)
    session.add_all(
        AIContextTurnRow(
            channel_id=channel_id,
            generation=context.generation,
            ordinal=ordinal,
            content_id=reference,
            sources=[source.model_dump(mode="json") for source in sources],
        )
        for ordinal, (reference, sources) in enumerate(
            zip(context.turns, context.turn_sources, strict=True), 1
        )
    )


async def _restore_admission(
    session: AsyncSession, channel_id: int, stopped_before_seq: int
) -> None:
    """Rebuild the cheap late-admission check from validated stop facts."""
    row = await session.get(AIAdmissionRow, channel_id)
    if stopped_before_seq == 0:
        if row is not None:
            await session.delete(row)
        return
    if row is None:
        session.add(
            AIAdmissionRow(
                channel_id=channel_id,
                stopped_before_seq=stopped_before_seq,
            )
        )
    else:
        row.stopped_before_seq = stopped_before_seq


async def _restore_observations(
    session: AsyncSession, channel_id: int, runs: tuple[Run, ...]
) -> None:
    """Backfill terminal summaries from facts in bounded event batches."""
    terminal_runs = [value for value in runs if value.status != "running"]
    for offset in range(0, len(terminal_runs), 500):
        batch = terminal_runs[offset : offset + 500]
        batch_ids = [value.id for value in batch]
        grouped_events: dict[str, list[AIEventRow]] = {}
        for event in await session.scalars(
            select(AIEventRow)
            .where(
                AIEventRow.channel_id == channel_id,
                AIEventRow.run_id.in_(batch_ids),
            )
            .order_by(AIEventRow.seq)
        ):
            if event.run_id is not None:
                grouped_events.setdefault(event.run_id, []).append(event)
        for value in batch:
            await reduce_terminal(
                session, value, tuple(grouped_events.get(value.id, ()))
            )
