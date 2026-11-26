"""Own durable input admission, atomic run claims and terminal transitions."""

import time
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from sqlalchemy import func, select

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    AIAdmissionRow,
    AIContextRow,
    AIContextTurnRow,
    AIEventCheckpointRow,
    AIEventRow,
    AIInputRow,
    AIInteractionInputRow,
    AIPersonaDefaultRow,
    AIPersonaRow,
    AIRunRow,
)
from apeiria.harness.facts.eventlog import (
    Events,
    active_attention,
    append,
    decode,
    validate_run,
)
from apeiria.harness.facts.materials import (
    attention_owner,
    expire,
    hold,
    put,
    release_context,
    release_context_refs,
)
from apeiria.harness.facts.observations import Observations, reduce_terminal
from apeiria.harness.facts.retention import RUN_OBSERVATION_WINDOW_MS
from apeiria.harness.facts.runs.helpers import (
    _assess,
    _changed_context,
    _check_approvals,
    _claimable_inputs,
    _context_matches,
    _input,
    _interaction_input,
    _pending_candidates,
    _release_supplements,
    _run,
    _run_context_matches,
    _valid_compaction_request,
    _valid_compaction_sources,
)
from apeiria.harness.facts.runs.restore import (
    _restore_admission,
    _restore_context,
    _restore_observations,
    _write_context_change,
)
from apeiria.harness.facts.sources import matching_prefix, project
from apeiria.harness.types import (
    CONTEXT_FORMAT,
    PAGE_LIMIT,
    ChannelState,
    ContextCommitted,
    ContextCompacted,
    ContextTurn,
    ContextUpdate,
    ConversationContext,
    DeliveryObserved,
    HarnessError,
    Input,
    InputAccepted,
    InputCue,
    InputsAssessed,
    InputsStopped,
    InteractionAccepted,
    InteractionInput,
    OutboundRequested,
    Outcome,
    PreparationChangedError,
    PreparedContext,
    Run,
    RunContext,
    RunEnded,
    RunStarted,
    RunSteered,
    ScheduledTask,
    _ContextSourcesChangedError,
    body_version,
)
from apeiria.messaging import InteractionRef, MessageError, MessageRef, MessageService
from apeiria.models import GenerationRequest, GenerationResult, UserMessage

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class Runs:
    """Commit lifecycle facts and their query indexes in the same write unit."""

    def __init__(self, gate: DbWriteGate, messages: MessageService) -> None:
        """Receive the fact owners explicitly without importing native platform APIs."""
        self._gate = gate
        self._messages = messages
        self.events = Events(gate)
        self.observations = Observations(gate)

    async def admit(
        self,
        reference: MessageRef,
        *,
        cue: InputCue = "direct",
        prefixes: tuple[str, ...] = (),
    ) -> Input:
        """Admit a persisted platform user input once, preserving unknown provenance."""
        message = await self._messages.resolve(reference)
        if (
            message.direction != "in"
            or message.sender_kind != "user"
            or message.origin.kind not in {"human", "unknown"}
        ):
            reason = "只有已持久化的平台用户输入可以作为消息触发依据"
            raise HarnessError(reason)
        prefix = matching_prefix(message, prefixes)
        async with self._gate.write() as session:
            existing = await session.scalar(
                select(AIInputRow).where(AIInputRow.message_id == reference.id)
            )
            if existing is not None:
                return _input(existing)
            if (
                message.created_at_ms + RUN_OBSERVATION_WINDOW_MS
                <= time.time_ns() // 1_000_000
            ):
                reason = "消息触发已超过 Harness 身份保留期限"
                raise HarnessError(reason)
            active = await session.scalar(
                select(AIRunRow.id)
                .where(
                    AIRunRow.channel_id == reference.channel_id,
                    AIRunRow.status == "running",
                )
                .limit(1)
            )
            fact = InputAccepted(
                reference=reference,
                cue="direct" if prefix is not None else cue,
                ready=prefix is not None or cue == "direct" or active is not None,
                prefix=prefix or None,
            )
            context = await session.get(AIContextRow, reference.channel_id)
            admission = await session.get(AIAdmissionRow, reference.channel_id)
            event = await append(
                session,
                reference.channel_id,
                f"input:{reference.id}",
                fact,
            )
            row = AIInputRow(
                message_id=reference.id,
                channel_id=reference.channel_id,
                seq=reference.seq,
                status=(
                    "settled"
                    if reference.seq
                    <= max(
                        context.discard_before_seq if context is not None else 0,
                        admission.stopped_before_seq if admission is not None else 0,
                    )
                    else "pending"
                ),
                accepted_seq=event.seq,
                cue=fact.cue,
                ready=fact.ready,
                prefix=fact.prefix,
            )
            session.add(row)
            return _input(row)

    async def admit_interaction(self, reference: InteractionRef) -> InteractionInput:
        """Admit only a persisted user poke addressed to this conversation's Bot."""
        interaction = await self._messages.resolve_interaction(reference)
        channel = await self._messages.get_channel(reference.channel_id)
        if (
            channel is None
            or interaction.kind != "poke"
            or interaction.source != "event"
            or interaction.target_user != channel.bot
            or interaction.actor == channel.bot
        ):
            reason = "只有有效的用户戳 Bot 事实可以触发 Harness"
            raise HarnessError(reason)
        async with self._gate.write() as session:
            existing = await session.get(AIInteractionInputRow, reference.id)
            if existing is not None:
                value = _interaction_input(existing)
                if value.reference != reference:
                    raise HarnessError("已接纳互动引用与持久触发索引不一致")
                return value
            if (
                interaction.created_at_ms + RUN_OBSERVATION_WINDOW_MS
                <= time.time_ns() // 1_000_000
            ):
                reason = "互动触发已超过 Harness 身份保留期限"
                raise HarnessError(reason)
            event = await append(
                session,
                reference.channel_id,
                f"interaction:{reference.id}",
                InteractionAccepted(reference=reference),
            )
            row = AIInteractionInputRow(
                interaction_id=reference.id,
                channel_id=reference.channel_id,
                status="pending",
                accepted_seq=event.seq,
                ready=False,
            )
            session.add(row)
            return _interaction_input(row)

    async def project(self, reference: MessageRef) -> UserMessage:
        """Project a valid source using only its originally recorded trigger prefix."""
        message = await self._messages.resolve(reference)
        async with self._gate.read() as session:
            row = await session.scalar(
                select(AIInputRow).where(AIInputRow.message_id == reference.id)
            )
            if row is not None and _input(row).reference != reference:
                raise HarnessError("输入投影的来源引用不一致")
            prefix = row.prefix if row is not None else None
        return project(message, prefix)

    async def assess(self, fact: InputsAssessed) -> tuple[Input, ...]:
        """Atomically release or settle the exact pending participation batch.

        A repeated assessment ID must name identical facts. An old context cannot
        authorize new execution, and a claimed or previously assessed source is
        never reclassified by a later result. Execution still resolves its source
        references before using their contents or performing actions.
        """
        async with self._gate.write() as session:
            return await _assess(session, fact)

    async def stop(self, boundary: MessageRef) -> int:
        """Settle pending triggers through one persisted administrator stop message."""
        message = await self._messages.resolve(boundary)
        if message.direction != "in" or message.sender_kind != "user":
            reason = "AI 停止边界必须是当前会话中的入站用户消息"
            raise HarnessError(reason)
        async with self._gate.write() as session:
            if await active_attention(session, boundary.channel_id) is not None:
                raise HarnessError("关注机会尚未结算，不能记录停止边界")
            active = await session.scalar(
                select(AIRunRow.id)
                .where(
                    AIRunRow.channel_id == boundary.channel_id,
                    AIRunRow.status == "running",
                )
                .limit(1)
            )
            if active is not None:
                reason = "AI 执行尚未安全收束，不能记录停止边界"
                raise HarnessError(reason)
            await append(
                session,
                boundary.channel_id,
                f"stop:{boundary.id}",
                InputsStopped(boundary=boundary),
            )
            admission = await session.get(AIAdmissionRow, boundary.channel_id)
            if admission is None:
                admission = AIAdmissionRow(
                    channel_id=boundary.channel_id,
                    stopped_before_seq=boundary.seq,
                )
                session.add(admission)
            else:
                admission.stopped_before_seq = max(
                    admission.stopped_before_seq, boundary.seq
                )
            pending = list(
                await session.scalars(
                    select(AIInputRow).where(
                        AIInputRow.channel_id == boundary.channel_id,
                        AIInputRow.status == "pending",
                        AIInputRow.seq <= boundary.seq,
                    )
                )
            )
            for row in pending:
                row.status = "settled"
            return len(pending)

    async def claim(  # noqa: C901, PLR0912 - validate context and trigger ownership.
        self,
        channel_id: int,
        context: RunContext,
        *,
        limit: int = 16,
        tasks: tuple[ScheduledTask, ...] = (),
        run_id: str | None = None,
        include_inputs: bool = True,
        include_interactions: bool = True,
    ) -> Run | None:
        """Atomically claim pending inputs only when their channel has no active run."""
        if channel_id < 1 or not 1 <= limit <= PAGE_LIMIT:
            reason = "AI 执行认领范围无效"
            raise HarnessError(reason)
        async with self._gate.write() as session:
            attending = await active_attention(session, channel_id)
            active = await session.scalar(
                select(AIRunRow.id)
                .where(AIRunRow.channel_id == channel_id, AIRunRow.status == "running")
                .limit(1)
            )
            if active is not None or attending is not None:
                return None
            stored_context = await session.get(AIContextRow, channel_id)
            if not _run_context_matches(context, stored_context):
                reason = "会话上下文已改变，需要重新准备执行"
                raise PreparationChangedError(reason)
            if context.persona_default_revision is not None:
                selected = await session.get(AIPersonaDefaultRow, 1)
                if (
                    selected is None
                    or selected.revision != context.persona_default_revision
                    or selected.persona_id != context.persona
                ):
                    reason = "全局默认人格已改变，需要重新准备执行"
                    raise PreparationChangedError(reason)
            if context.persona_version is not None:
                persona = await session.get(AIPersonaRow, context.persona)
                if (
                    persona is None
                    or body_version(persona.body) != context.persona_version
                ):
                    reason = "人格正文已改变，需要重新准备执行"
                    raise PreparationChangedError(reason)
            if any(task.channel_id != channel_id for task in tasks):
                raise HarnessError("定时任务与执行会话不一致")
            if len({task.id for task in tasks}) != len(tasks):
                raise HarnessError("一次执行不能重复认领同一任务发生项")
            rows, interaction_rows = await _pending_candidates(
                session,
                channel_id,
                context,
                limit,
                include_inputs=include_inputs,
                include_interactions=include_interactions,
            )
            if await _check_approvals(
                session,
                channel_id,
                [],
                context,
                steering=False,
                interaction_rows=interaction_rows,
            ):
                rows, interaction_rows = await _pending_candidates(
                    session,
                    channel_id,
                    context,
                    limit,
                    include_inputs=include_inputs,
                    include_interactions=include_interactions,
                )
            if not rows and not interaction_rows and not tasks:
                return None
            if include_inputs and len(rows) < limit:
                supplements = list(
                    await session.scalars(
                        select(AIInputRow)
                        .where(
                            AIInputRow.channel_id == channel_id,
                            AIInputRow.status == "pending",
                            AIInputRow.ready.is_(False),
                        )
                        .order_by(AIInputRow.accepted_seq)
                        .limit(limit - len(rows))
                    )
                )
                await _release_supplements(session, supplements, context.generation)
                rows.extend(supplements)
                rows.sort(key=lambda row: row.accepted_seq)
            refs = tuple(_input(row).reference for row in rows)
            identity = run_id or uuid4().hex
            interaction_refs = tuple(
                _interaction_input(row).reference for row in interaction_rows
            )
            event = await append(
                session,
                channel_id,
                f"run:{identity}:start",
                RunStarted(
                    run_id=identity,
                    context=context,
                    inputs=refs,
                    interactions=interaction_refs,
                    tasks=tasks,
                ),
            )
            run = AIRunRow(
                id=identity,
                channel_id=channel_id,
                status="running",
                context=context.model_dump(mode="json"),
                inputs=[ref.model_dump(mode="json") for ref in refs],
                interactions=[
                    reference.model_dump(mode="json") for reference in interaction_refs
                ],
                tasks=[task.model_dump(mode="json") for task in tasks],
                started_at_ms=event.created_at_ms,
            )
            session.add(run)
            await session.flush()
            for row in rows:
                row.status = "claimed"
                row.run_id = identity
            for row in interaction_rows:
                row.status = "claimed"
                row.run_id = identity
            return _run(run)

    async def change_context(
        self,
        snapshot: ConversationContext,
        boundary: MessageRef,
        *,
        reason: Literal["reset", "persona", "mode"],
        persona_id: str | None,
        mode: Literal["session", "heuristic"] | None = None,
    ) -> ConversationContext:
        """Atomically change one context generation between settled runs."""
        if (
            snapshot.channel_id < 1
            or boundary.channel_id != snapshot.channel_id
            or (reason == "mode" and (mode is None or mode == snapshot.mode))
            or (reason != "mode" and mode is not None)
        ):
            reason_text = "会话控制参数无效"
            raise HarnessError(reason_text)
        async with self._gate.write() as session:
            if await active_attention(session, snapshot.channel_id) is not None:
                raise HarnessError("关注机会尚未结算，不能更改上下文")
            current = await session.get(AIContextRow, snapshot.channel_id)
            if not _context_matches(snapshot, current):
                reason_text = "会话状态已改变，请重新读取"
                raise PreparationChangedError(reason_text)
            active = await session.scalar(
                select(AIRunRow.id)
                .where(
                    AIRunRow.channel_id == snapshot.channel_id,
                    AIRunRow.status == "running",
                )
                .limit(1)
            )
            if active is not None:
                reason_text = "会话仍有未收束的执行，不能更改上下文"
                raise HarnessError(reason_text)
            if reason == "reset" and (
                snapshot.mode != "session" or persona_id != snapshot.persona_id
            ):
                reason_text = "当前会话不支持该上下文重置"
                raise HarnessError(reason_text)
            if reason == "persona" and persona_id == snapshot.persona_id:
                reason_text = "当前会话已经使用该人格绑定"
                raise HarnessError(reason_text)
            if reason == "mode" and persona_id != snapshot.persona_id:
                raise HarnessError("模式切换不能更改会话人格")
            if (
                persona_id is not None
                and await session.get(AIPersonaRow, persona_id) is None
            ):
                reason_text = "未找到人格，请检查名称或 ID"
                raise HarnessError(reason_text)
            fact = _changed_context(
                snapshot,
                boundary,
                reason=reason,
                persona_id=persona_id,
                mode=mode,
            )
            await _write_context_change(session, snapshot, fact)
            return ConversationContext(
                channel_id=snapshot.channel_id,
                mode=fact.mode,
                generation=fact.generation,
                revision=fact.revision,
                cursor_id=fact.cursor_id,
                cursor_seq=fact.cursor_seq,
                persona_id=fact.persona_id,
                discard_before_seq=fact.discard_before_seq,
            )

    async def context_channels(
        self, *, after: int = 0, limit: int = 100
    ) -> tuple[int, ...]:
        """Page channels with durable context projections for mode reconciliation."""
        if after < 0 or not 1 <= limit <= PAGE_LIMIT:
            raise HarnessError("会话上下文查询范围无效")
        async with self._gate.read() as session:
            return tuple(
                await session.scalars(
                    select(AIContextRow.channel_id)
                    .where(AIContextRow.channel_id > after)
                    .order_by(AIContextRow.channel_id)
                    .limit(limit)
                )
            )

    async def compact_context(  # noqa: C901 - owns the atomic compaction transition.
        self,
        prepared: PreparedContext,
        boundary: MessageRef,
        turn: ContextTurn,
        *,
        request: GenerationRequest | None = None,
        result: GenerationResult | None = None,
    ) -> ConversationContext:
        """Replace an idle session context and its control boundary atomically."""
        snapshot = prepared.snapshot
        channel_id = snapshot.channel_id
        if snapshot.mode != "session" or boundary.channel_id != channel_id:
            reason = "仅会话式上下文支持 compact"
            raise HarnessError(reason)
        if (request is None) != (result is None):
            raise HarnessError("上下文摘要请求与结果必须同时提供")
        if (
            request is not None
            and result is not None
            and not _valid_compaction_request(request, result)
        ):
            raise HarnessError("上下文摘要调用不符合无工具完整输出契约")
        sources = turn.sources
        if not _valid_compaction_sources(prepared, boundary, turn):
            raise HarnessError("压缩上下文来源缺失、重复或越过准备边界")
        async with self._gate.write() as session:
            row = await session.get(AIContextRow, channel_id)
            if not _context_matches(snapshot, row):
                raise PreparationChangedError("上下文在手动压缩期间已改变")
            active = await session.scalar(
                select(AIRunRow.id)
                .where(
                    AIRunRow.channel_id == channel_id,
                    AIRunRow.status == "running",
                )
                .limit(1)
            )
            if active is not None or await active_attention(session, channel_id):
                raise PreparationChangedError("会话仍有执行或关注判断，不能压缩")
            stored = tuple(
                await session.scalars(
                    select(AIContextTurnRow)
                    .where(
                        AIContextTurnRow.channel_id == channel_id,
                        AIContextTurnRow.generation == snapshot.generation,
                    )
                    .order_by(AIContextTurnRow.ordinal)
                )
            )
            if tuple(item.content_id for item in stored) != snapshot.turns:
                raise PreparationChangedError("上下文轮次在手动压缩期间已改变")
            try:
                for source in sources:
                    await self._messages.resolve(source)
            except MessageError as exc:
                raise _ContextSourcesChangedError(
                    "压缩期间上下文来源已撤回或清理"
                ) from exc
            content_id = await put(
                session,
                str(channel_id),
                CONTEXT_FORMAT,
                turn.model_dump(mode="json"),
                owner_kind="context",
            )
            fact = ContextCompacted(
                generation=snapshot.generation,
                revision=snapshot.revision + 1,
                previous_turns=snapshot.turns,
                keep_count=len(prepared.turns),
                turn_ref=content_id,
                turn_sources=sources,
                boundary=boundary,
                cursor_id=prepared.cursor_id,
                cursor_seq=prepared.cursor_seq,
                call_id=result.call_id if result is not None else None,
                prompt_version="im-context-summary-1" if result is not None else None,
            )
            await append(
                session,
                channel_id,
                f"context:{channel_id}:{fact.revision}",
                fact,
            )
            for item in stored:
                await session.delete(item)
            session.add(
                AIContextTurnRow(
                    channel_id=channel_id,
                    generation=snapshot.generation,
                    ordinal=1,
                    content_id=content_id,
                    sources=[source.model_dump(mode="json") for source in sources],
                )
            )
            if row is None:
                row = AIContextRow(channel_id=channel_id)
                session.add(row)
            row.mode = "session"
            row.generation = snapshot.generation
            row.revision = fact.revision
            row.cursor_id = prepared.cursor_id
            row.cursor_seq = prepared.cursor_seq
            row.turn_count = 1
            await release_context(session, channel_id, (content_id,))
            return ConversationContext(
                channel_id=channel_id,
                mode="session",
                generation=snapshot.generation,
                revision=fact.revision,
                cursor_id=fact.cursor_id,
                cursor_seq=fact.cursor_seq,
                persona_id=snapshot.persona_id,
                discard_before_seq=snapshot.discard_before_seq,
                turns=(content_id,),
                represented=prepared.represented,
                outbound_ids=snapshot.outbound_ids,
                turn_sources=(sources,),
            )

    async def steer(
        self,
        identity: str,
        *,
        limit: int = 16,
        tasks: tuple[ScheduledTask, ...] = (),
    ) -> Run:
        """Atomically attach pending messages or scheduled tasks at a safe point."""
        if not 1 <= limit <= PAGE_LIMIT:
            reason = "steer 输入认领范围无效"
            raise HarnessError(reason)
        async with self._gate.write() as session:
            run = await session.get(AIRunRow, identity)
            if run is None or run.status != "running":
                reason = "仅活动执行可以接收 steer 输入"
                raise HarnessError(reason)
            rows = await _claimable_inputs(
                session, run.channel_id, _run(run).context, limit, steering=True
            )
            if any(task.channel_id != run.channel_id for task in tasks):
                raise HarnessError("定时任务与执行会话不一致")
            if not rows and not tasks:
                return _run(run)
            await _release_supplements(session, rows, run.context.get("generation", 0))
            references = tuple(_input(row).reference for row in rows)
            offset = len(run.inputs) + len(run.tasks)
            existing_task_ids = {item["id"] for item in run.tasks}
            if len({task.id for task in tasks}) != len(tasks) or any(
                task.id in existing_task_ids for task in tasks
            ):
                raise HarnessError("定时任务发生项已属于当前执行")
            fact = RunSteered(run_id=identity, inputs=references, tasks=tasks)
            await append(
                session,
                run.channel_id,
                f"run:{identity}:steer:{offset}",
                fact,
            )
            run.inputs = [
                *run.inputs,
                *(reference.model_dump(mode="json") for reference in references),
            ]
            run.tasks = [
                *run.tasks,
                *(task.model_dump(mode="json") for task in tasks),
            ]
            for row in rows:
                row.status = "claimed"
                row.run_id = identity
            await session.flush()
            await validate_run(session, identity)
            return _run(run)

    async def finish(
        self,
        identity: str,
        outcome: Outcome,
        *,
        context: ContextUpdate | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> Run:
        """Commit a terminal and settle only inputs actually claimed by this run."""
        return await self._finish(
            identity,
            outcome,
            context=context,
            error_code=error_code,
            error_message=error_message,
        )

    async def _finish(
        self,
        identity: str,
        outcome: Outcome,
        *,
        context: ContextUpdate | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        validate: bool = True,
    ) -> Run:
        """Record one terminal, optionally trusting a just-replayed recovery state."""
        async with self._gate.write() as session:
            row = await session.get(AIRunRow, identity)
            if row is None:
                reason = "AI 执行不存在"
                raise HarnessError(reason)
            if row.status != "running":
                if row.status != outcome:
                    reason = "AI 执行已经结束，不能覆盖已有终态"
                    raise HarnessError(reason)
                return _run(row)
            if context is not None:
                invalidation_only = (
                    context.invalidate
                    and not context.turns
                    and not context.new_turn.messages
                    and not context.new_turn.sources
                )
                if outcome not in {"finished", "silent"} and not invalidation_only:
                    reason = "只有正常收束的执行可以推进会话上下文"
                    raise HarnessError(reason)
                expected = row.context.get("context_revision", 0)
                generation = row.context.get("generation", 0)
                if (
                    context.expected_revision != expected
                    or context.generation != generation
                    or context.mode != row.context.get("mode", "session")
                ):
                    reason = "执行上下文版本已改变，不能提交过期内容"
                    raise PreparationChangedError(reason)
                await self._commit_context(session, row, context)
            confirmed_at = time.time_ns() // 1_000_000
            last_activity = await session.scalar(
                select(AIEventRow.created_at_ms)
                .where(AIEventRow.run_id == identity)
                .order_by(AIEventRow.id.desc())
                .limit(1)
            )
            if last_activity is None:
                reason = "AI 执行缺少持久活动，不能确定终态保留年龄"
                raise HarnessError(reason)
            retention_at = last_activity if outcome == "interrupted" else confirmed_at
            fact = RunEnded(
                run_id=identity,
                outcome=outcome,
                retention_at_ms=retention_at,
                error_code=error_code,
                error_message=error_message,
            )
            event = await append(
                session,
                row.channel_id,
                f"run:{identity}:end",
                fact,
                created_at_ms=confirmed_at,
            )
            if validate:
                await validate_run(session, identity)
            row.status = outcome
            row.ended_at_ms = event.created_at_ms
            row.retention_at_ms = retention_at
            await expire(session, identity, retention_at)
            inputs = await session.scalars(
                select(AIInputRow).where(AIInputRow.run_id == identity)
            )
            for item in inputs:
                item.status = "settled"
            event_rows = tuple(
                await session.scalars(
                    select(AIEventRow)
                    .where(AIEventRow.run_id == identity)
                    .order_by(AIEventRow.seq)
                )
            )
            await reduce_terminal(session, _run(row), event_rows)
            return _run(row)

    async def _commit_context(
        self, session: AsyncSession, run: AIRunRow, context: ContextUpdate
    ) -> None:
        """Commit context material, event and projection in the run transaction."""
        current = await session.get(AIContextRow, run.channel_id)
        generation = current.generation if current is not None else 0
        revision = current.revision if current is not None else 0
        mode = current.mode if current is not None else "session"
        if (
            generation != context.generation
            or revision != context.expected_revision
            or mode != context.mode
            or context.expected_turn_count
            != (current.turn_count if current is not None else 0)
            or len(context.turns) > context.expected_turn_count
        ):
            reason = "会话上下文版本或范围无效，不能提交"
            raise PreparationChangedError(reason)

        inherited = tuple(
            MessageRef.model_validate(value)
            for value in (current.represented if current is not None else ())
        )
        for source in context.represented:
            if source.id > context.cursor_id and source not in inherited:
                message = await self._messages.resolve(source)
                if message.direction != "out":
                    raise HarnessError("游标之外的逐条已读引用必须来自实际出站消息")
        inputs = _run(run).inputs
        for source in context.new_turn.sources:
            if source.id > context.cursor_id or source.seq > context.cursor_seq:
                message = await self._messages.resolve(source)
                if message.direction != "out" or message.caused_by not in inputs:
                    raise HarnessError("超出历史游标的材料必须是当前输入的实际回复")

        reference = await put(
            session,
            run.id,
            CONTEXT_FORMAT,
            context.new_turn.model_dump(mode="json"),
        )
        await hold(session, reference, "context", str(run.channel_id))
        dropped_rows = list(
            await session.scalars(
                select(AIContextTurnRow).where(
                    AIContextTurnRow.channel_id == run.channel_id,
                    AIContextTurnRow.generation == generation,
                    AIContextTurnRow.ordinal > len(context.turns),
                )
            )
        )
        dropped_refs = tuple(item.content_id for item in dropped_rows)
        for item in dropped_rows:
            await session.delete(item)
        ordinal = len(context.turns) + 1
        session.add(
            AIContextTurnRow(
                channel_id=run.channel_id,
                generation=generation,
                ordinal=ordinal,
                content_id=reference,
                sources=[
                    source.model_dump(mode="json")
                    for source in context.new_turn.sources
                ],
            )
        )

        run_events = [
            decode(event)
            for event in await session.scalars(
                select(AIEventRow)
                .where(AIEventRow.run_id == run.id)
                .order_by(AIEventRow.id)
            )
        ]
        sent_outbounds = {
            event.fact.outbound_id
            for event in run_events
            if isinstance(event.fact, DeliveryObserved) and event.fact.status == "sent"
        }
        known_outbounds = {
            event.fact.outbound_id
            for event in run_events
            if isinstance(event.fact, OutboundRequested)
        }
        sent_refs = tuple(
            ref
            for event in run_events
            if isinstance(event.fact, DeliveryObserved) and event.fact.status == "sent"
            for ref in event.fact.messages
        )
        represented = {
            ref.id: ref
            for ref in (*context.represented, *sent_refs)
            if ref.id > context.cursor_id
        }
        outbound_ids = tuple(
            sorted(set(context.outbound_ids) | (known_outbounds & sent_outbounds))
        )
        fact = ContextCommitted(
            run_id=run.id,
            mode=context.mode,
            generation=context.generation,
            revision=context.expected_revision + 1,
            keep_count=len(context.turns),
            ordinal=ordinal,
            turn_ref=reference,
            turn_sources=context.new_turn.sources,
            cursor_id=context.cursor_id,
            cursor_seq=context.cursor_seq,
            represented=tuple(represented[key] for key in sorted(represented)),
            outbound_ids=outbound_ids,
        )
        await append(
            session,
            run.channel_id,
            f"context:{run.channel_id}:{fact.revision}",
            fact,
        )
        if current is None:
            current = AIContextRow(channel_id=run.channel_id)
            session.add(current)
        current.mode = fact.mode
        current.generation = fact.generation
        current.revision = fact.revision
        current.cursor_id = fact.cursor_id
        current.cursor_seq = fact.cursor_seq
        current.turn_count = fact.ordinal
        current.represented = [ref.model_dump(mode="json") for ref in fact.represented]
        current.outbound_ids = list(fact.outbound_ids)
        await release_context_refs(
            session,
            run.channel_id,
            generation,
            dropped_refs,
            (*context.turns, reference),
        )

    async def get(self, identity: str) -> Run | None:
        """Read current detached processing state without claiming delivery success."""
        async with self._gate.read() as session:
            row = await session.get(AIRunRow, identity)
            return _run(row) if row is not None else None

    async def active(self, channel_id: int) -> Run | None:
        """Read the single running channel execution, if one is still unsettled."""
        async with self._gate.read() as session:
            row = await session.scalar(
                select(AIRunRow)
                .where(AIRunRow.channel_id == channel_id, AIRunRow.status == "running")
                .limit(1)
            )
            return _run(row) if row is not None else None

    async def context_generation(self, channel_id: int) -> int:
        """Read the current context generation without replaying channel facts."""
        async with self._gate.read() as session:
            row = await session.get(AIContextRow, channel_id)
            return row.generation if row is not None else 0

    async def pending(
        self, channel_id: int, *, limit: int = 100, ready: bool | None = None
    ) -> tuple[Input, ...]:
        """Read a bounded page of inputs still available for a future run."""
        if channel_id < 1 or not 1 <= limit <= PAGE_LIMIT:
            reason = "AI 待处理输入查询范围无效"
            raise HarnessError(reason)
        async with self._gate.read() as session:
            query = (
                select(AIInputRow)
                .where(
                    AIInputRow.channel_id == channel_id, AIInputRow.status == "pending"
                )
                .order_by(AIInputRow.accepted_seq)
                .limit(limit)
            )
            if ready is not None:
                query = query.where(AIInputRow.ready.is_(ready))
            rows = await session.scalars(query)
            return tuple(_input(row) for row in rows)

    async def pending_interactions(
        self, channel_id: int, *, limit: int = 100, ready: bool | None = None
    ) -> tuple[InteractionInput, ...]:
        """Read a bounded page of interaction triggers without message coercion."""
        if channel_id < 1 or not 1 <= limit <= PAGE_LIMIT:
            reason = "AI 待处理互动查询范围无效"
            raise HarnessError(reason)
        async with self._gate.read() as session:
            query = (
                select(AIInteractionInputRow)
                .where(
                    AIInteractionInputRow.channel_id == channel_id,
                    AIInteractionInputRow.status == "pending",
                )
                .order_by(AIInteractionInputRow.accepted_seq)
                .limit(limit)
            )
            if ready is not None:
                query = query.where(AIInteractionInputRow.ready.is_(ready))
            rows = await session.scalars(query)
            return tuple(_interaction_input(row) for row in rows)

    async def pending_channels(
        self, *, after: int = 0, limit: int = 100
    ) -> tuple[int, ...]:
        """Page channels with unclaimed input for startup recovery, without effects."""
        if after < 0 or not 1 <= limit <= PAGE_LIMIT:
            reason = "AI 待处理会话查询范围无效"
            raise HarnessError(reason)
        async with self._gate.read() as session:
            channels = (
                select(AIInputRow.channel_id.label("channel_id"))
                .where(AIInputRow.status == "pending")
                .union(
                    select(AIInteractionInputRow.channel_id.label("channel_id")).where(
                        AIInteractionInputRow.status == "pending"
                    )
                )
                .subquery()
            )
            return tuple(
                await session.scalars(
                    select(channels.c.channel_id)
                    .where(channels.c.channel_id > after)
                    .order_by(channels.c.channel_id)
                    .limit(limit)
                )
            )

    async def recover(self, *, compact: bool = True) -> None:
        """Rebuild projections and interrupt abandoned Runs without replaying effects.

        Args:
            compact: Whether to finalize event retention now. Runtime assembly
                defers this until background task interruption facts are committed.
        """
        async with self._gate.read() as session:
            channels = list(
                await session.scalars(
                    select(AIEventRow.channel_id).union(
                        select(AIEventCheckpointRow.channel_id),
                        select(AIRunRow.channel_id),
                        select(AIInputRow.channel_id),
                        select(AIInteractionInputRow.channel_id),
                    )
                )
            )
        for channel_id in channels:
            state = await self.events.replay(channel_id)
            await self._restore(state)
            for opportunity in state.opportunities:
                if opportunity.outcome == "checking":
                    await self.assess(
                        InputsAssessed(
                            assessment_id=opportunity.started.assessment_id,
                            inputs=opportunity.started.inputs,
                            interactions=opportunity.started.interactions,
                            generation=opportunity.started.generation,
                            outcome="interrupted",
                            code="recovery",
                        )
                    )
            for run in state.runs:
                if run.status == "running":
                    await self._finish(
                        run.id,
                        "interrupted",
                        error_code="interrupted",
                        error_message="实例关闭时中断了本轮执行",
                        validate=False,
                    )
        if compact:
            await self.compact_events()
        await self.observations._purge_expired()

    async def compact_events(self) -> None:
        """Finalize event retention after all recovery owners settle their facts."""
        async with self._gate.read() as session:
            channels = tuple(
                await session.scalars(
                    select(AIEventRow.channel_id).union(
                        select(AIEventCheckpointRow.channel_id)
                    )
                )
            )
        for channel_id in channels:
            await self.events.compact(channel_id)

    async def _restore(self, state: ChannelState) -> None:  # noqa: PLR0915 - one transaction rebuilds the owned projections atomically.
        """Repair query rows from one unchanged, validated authoritative prefix."""
        async with self._gate.write() as session:
            last = (
                await session.scalar(
                    select(func.max(AIEventRow.seq)).where(
                        AIEventRow.channel_id == state.channel_id
                    )
                )
                or 0
            )
            checkpoint = await session.get(AIEventCheckpointRow, state.channel_id)
            if checkpoint is not None:
                last = max(last, checkpoint.through_seq)
            runs = {
                row.id: row
                for row in await session.scalars(
                    select(AIRunRow).where(AIRunRow.channel_id == state.channel_id)
                )
            }
            inputs = {
                row.message_id: row
                for row in await session.scalars(
                    select(AIInputRow).where(AIInputRow.channel_id == state.channel_id)
                )
            }
            interaction_inputs = {
                row.interaction_id: row
                for row in await session.scalars(
                    select(AIInteractionInputRow).where(
                        AIInteractionInputRow.channel_id == state.channel_id
                    )
                )
            }
            if (
                last != state.last_seq
                or not set(runs) <= {run.id for run in state.runs}
                or not set(inputs) <= {value.reference.id for value in state.inputs}
                or not set(interaction_inputs)
                <= {value.reference.id for value in state.interaction_inputs}
            ):
                reason = "AI 恢复期间事实发生变化或查询状态缺少来源，已停止恢复"
                raise HarnessError(reason)
            for value in state.runs:
                row = runs.get(value.id)
                if row is None:
                    row = AIRunRow(id=value.id, channel_id=state.channel_id)
                    session.add(row)
                row.status = value.status
                row.context = value.context.model_dump(mode="json")
                row.inputs = [ref.model_dump(mode="json") for ref in value.inputs]
                row.interactions = [
                    ref.model_dump(mode="json") for ref in value.interactions
                ]
                row.tasks = [task.model_dump(mode="json") for task in value.tasks]
                row.started_at_ms = value.started_at_ms
                row.ended_at_ms = value.ended_at_ms
                row.retention_at_ms = value.retention_at_ms
                await expire(session, value.id, value.retention_at_ms)
            await session.flush()
            for value in state.inputs:
                row = inputs.get(value.reference.id)
                if row is None:
                    row = AIInputRow(
                        message_id=value.reference.id,
                        channel_id=state.channel_id,
                        seq=value.reference.seq,
                    )
                    session.add(row)
                row.seq = value.reference.seq
                row.status = value.status
                row.run_id = value.run_id
                row.accepted_seq = value.accepted_seq
                row.cue = value.cue
                row.ready = value.ready
                row.assessment_id = value.assessment_id
                row.prefix = value.prefix
            for value in state.interaction_inputs:
                row = interaction_inputs.get(value.reference.id)
                if row is None:
                    row = AIInteractionInputRow(
                        interaction_id=value.reference.id,
                        channel_id=state.channel_id,
                    )
                    session.add(row)
                row.status = value.status
                row.run_id = value.run_id
                row.accepted_seq = value.accepted_seq
                row.assessment_id = value.assessment_id
                row.ready = value.ready
            for opportunity in state.opportunities:
                await expire(
                    session,
                    attention_owner(
                        state.channel_id, opportunity.started.assessment_id
                    ),
                    opportunity.retention_at_ms,
                    owner_kind="attention",
                )
            await _restore_context(session, state.channel_id, state.context)
            await _restore_admission(
                session, state.channel_id, state.stopped_before_seq
            )
            await _restore_observations(session, state.channel_id, state.runs)
