"""Own memory write transactions, version chains and source-level locks."""

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import cast
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy import text as text_sql
from sqlalchemy.ext.asyncio import AsyncSession

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    MemoryAuditRow,
    MemoryEvidenceRow,
    MemoryItemRow,
    MemoryMaintenanceStateRow,
    MemoryTombstoneRow,
    MemoryVectorRow,
)
from apeiria.messaging import Message, MessageRef
from apeiria.text.tokenizer import Tokenizer

from . import text
from .access import AccessContext, PreparedWrite, SourceMessage
from .types import (
    MemoryAccessState,
    MemoryAttribution,
    MemoryAudience,
    MemoryAuditAction,
    MemoryConflict,
    MemoryCurrency,
    MemoryEmbedding,
    MemoryEraseReceipt,
    MemoryEvidence,
    MemoryItem,
    MemoryLifecycle,
    MemoryOperationError,
    MemoryPage,
    MemoryReceiptStatus,
    MemoryScope,
    MemorySubject,
    MemorySubjectKind,
    MemoryWriteReceipt,
)

MAX_SUPERSEDE_DEPTH = 16
DEDUPE_THRESHOLD = 0.86
MAX_ADMIN_PAGE = 100


@dataclass(frozen=True, slots=True)
class Rejection:
    """Retain one rejected write outcome for a synchronized tool response."""

    status: MemoryReceiptStatus
    reason: str
    conflict: MemoryConflict | None = None


class MemoryRecords:
    """Persist authorized memory items, evidence, chains and audit facts."""

    def __init__(self, gate: DbWriteGate, tokenizer: Tokenizer) -> None:
        """Bind the storage gate and the shared lexical projector."""
        self._gate = gate
        self._tokenizer = tokenizer

    async def create(
        self,
        plan: PreparedWrite,
        *,
        run_id: str,
        actor: str,
        context: AccessContext,
        embedding: MemoryEmbedding | None = None,
    ) -> MemoryWriteReceipt:
        """Commit one new assertion after tombstone, idempotency and dedupe gates."""
        return await self._commit(
            plan,
            run_id=run_id,
            actor=actor,
            target=None,
            context=context,
            embedding=embedding,
        )

    async def supersede(  # noqa: PLR0911 - explicit gate inputs.
        self,
        plan: PreparedWrite,
        target_id: str,
        *,
        run_id: str,
        actor: str,
        context: AccessContext,
        embedding: MemoryEmbedding | None = None,
    ) -> MemoryWriteReceipt:
        """Commit a same-subject successor after validating the current chain."""
        async with self._gate.write() as session:
            target = await session.get(MemoryItemRow, target_id)
            if target is None:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_conflict", "目标记忆不存在或已被清除"),
                )
            key = _evidence_key(
                run_id, "supersede", plan.subject, plan.assertion, plan.evidence
            )
            replay = await self._replay(session, key)
            if replay is not None:
                return replay
            if not visible(target, context):
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_policy", "目标记忆不在当前可见范围"),
                )
            if target.currency != "current" or target.lifecycle != "present":
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_conflict", "目标记忆已不是当前有效版本"),
                )
            if subject_key(target) != plan.subject.key:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_policy", "跨主体替代应改为并列新增"),
                )
            cycle = await self._validate_chain(session, target)
            if cycle is not None:
                return await self._reject(session, actor, cycle)
            erased = await self._assert_not_tombstoned(
                session, target.id, plan.evidence, plan.subject
            )
            if erased:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_erased", "记忆目标或来源已被永久擦除"),
                )
            return await self._insert(
                session,
                plan,
                actor=actor,
                target=target,
                idempotency_key=key,
                embedding=embedding,
            )

    async def retract(  # noqa: PLR0911 - ordered gate rejections.
        self,
        target_id: str,
        evidence: tuple[SourceMessage, ...],
        *,
        run_id: str,
        actor: str,
        context: AccessContext,
    ) -> MemoryWriteReceipt:
        """Mark one person-owned item retracted when its owner is the only sender."""
        async with self._gate.write() as session:
            target = await session.get(MemoryItemRow, target_id)
            if target is None:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_conflict", "目标记忆不存在或已被清除"),
                )
            subject = _subject(target)
            keys = _evidence_key(run_id, "retract", subject, "", evidence)
            replay = await self._replay(session, keys)
            if replay is not None:
                return replay
            if not visible(target, context):
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_policy", "目标记忆不在当前可见范围"),
                )
            if target.currency != "current" or target.lifecycle != "present":
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_conflict", "目标记忆已不是当前有效版本"),
                )
            if target.subject_kind != "person":
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_policy", "群主体记忆不能由个人撤回"),
                )
            senders = {
                source.message.sender for source in evidence if _human(source.message)
            }
            if senders != {target.subject_id} or any(
                not _human(source.message) for source in evidence
            ):
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_policy", "撤回证据必须唯一来自主体本人"),
                )
            erased = await self._assert_not_tombstoned(
                session, target_id, evidence, subject
            )
            if erased:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_erased", "记忆目标或来源已被永久擦除"),
                )
            target.currency = "retracted"
            target.updated_at_ms = max(target.updated_at_ms, context.now_ms)
            await self._audit(
                session,
                action="retract",
                actor=actor,
                memory_id=target_id,
                idempotency_key=keys,
                detail={"status": "committed"},
            )
            return MemoryWriteReceipt(status="committed", memory_id=target_id)

    async def archive(
        self,
        target_id: str,
        *,
        run_id: str,
        actor: str,
        context: AccessContext,
    ) -> MemoryWriteReceipt:
        """Archive one visible current item without changing its assertion."""
        async with self._gate.write() as session:
            target = await session.get(MemoryItemRow, target_id)
            if target is None:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_conflict", "目标记忆不存在或已被清除"),
                )
            subject = _subject(target)
            key = _evidence_key(run_id, "archive", subject, "", ())
            replay = await self._replay(session, key)
            if replay is not None:
                return replay
            if not visible(target, context):
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_policy", "目标记忆不在当前可见范围"),
                )
            if target.currency != "current" or target.lifecycle != "present":
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_conflict", "目标记忆已不是当前有效版本"),
                )
            erased = await self._assert_not_tombstoned(
                session, target_id, None, subject
            )
            if erased:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_erased", "记忆目标或来源已被永久擦除"),
                )
            target.access = "archived"
            target.updated_at_ms = max(target.updated_at_ms, context.now_ms)
            await self._audit(
                session,
                action="archive",
                actor=actor,
                memory_id=target_id,
                idempotency_key=key,
                detail={"status": "committed"},
            )
            return MemoryWriteReceipt(status="committed", memory_id=target_id)

    async def erase_memory(
        self,
        identity: str,
        context: AccessContext | None,
        *,
        actor: str,
        reason: str,
        admin: bool = False,
    ) -> MemoryEraseReceipt:
        """Erase one visible item and every successor after writing its lock first."""
        if not admin and context is None:
            return MemoryEraseReceipt(
                status="rejected",
                target_kind="memory",
                target_key=identity,
                reason="擦除需要当前轮次的可见范围",
            )
        async with self._gate.write() as session:
            target = await session.get(MemoryItemRow, identity)
            if target is None or (
                not admin and (context is None or not visible(target, context))
            ):
                return MemoryEraseReceipt(
                    status="no_hit", target_kind="memory", target_key=identity
                )
            if target.subject_kind == "group" and not admin:
                return MemoryEraseReceipt(
                    status="rejected",
                    target_kind="memory",
                    target_key=identity,
                    reason="群主体记忆仅允许管理员擦除",
                )
            if not admin:
                assert context is not None
                subject = _subject(target)
                senders = {
                    source.message.sender
                    for source in context.sources
                    if _human(source.message)
                }
                if senders != {subject.id}:
                    return MemoryEraseReceipt(
                        status="rejected",
                        target_kind="memory",
                        target_key=identity,
                        reason="擦除需要主体本人在当前轮次的明确请求",
                    )
            else:
                subject = _subject(target)
            chain = await self._successors(session, target)
            for row in chain:
                await self._lock(session, "memory", row.id, actor, reason)
            await session.flush()
            await self._erase_rows(session, chain, actor, reason)
            return MemoryEraseReceipt(
                status="erased", target_kind="memory", target_key=identity
            )

    async def erase_source(
        self,
        channel_id: int,
        seq: int,
        *,
        actor: str,
        reason: str,
        tombstone: bool,
    ) -> int:
        """Erase every item citing one source message and optionally lock it."""
        key = f"{channel_id}:{seq}"
        async with self._gate.write() as session:
            if tombstone:
                await self._lock(session, "source", key, actor, reason)
            identities = tuple(
                await session.scalars(
                    select(MemoryEvidenceRow.memory_id)
                    .where(
                        MemoryEvidenceRow.channel_id == channel_id,
                        MemoryEvidenceRow.seq == seq,
                    )
                    .distinct()
                )
            )
            if not identities:
                return 0
            rows = [
                row
                for identity in identities
                if (row := await session.get(MemoryItemRow, identity)) is not None
            ]
            chain = await self._successors(session, *rows)
            for row in chain:
                await self._lock(session, "memory", row.id, actor, reason)
            await session.flush()
            await self._erase_rows(session, chain, actor, reason)
            return len(chain)

    async def maintenance_state(self, channel_id: int) -> tuple[int, int]:
        """Return one channel's recall and evidence cursors."""
        async with self._gate.read() as session:
            row = await session.get(MemoryMaintenanceStateRow, channel_id)
            return (row.recall_cursor, row.evidence_cursor) if row else (0, 0)

    async def advance_maintenance(
        self, channel_id: int, *, recall_cursor: int, evidence_cursor: int
    ) -> None:
        """Persist cursors only after their preceding erasures committed."""
        async with self._gate.write() as session:
            row = await session.get(MemoryMaintenanceStateRow, channel_id)
            if row is None:
                session.add(
                    MemoryMaintenanceStateRow(
                        channel_id=channel_id,
                        recall_cursor=recall_cursor,
                        evidence_cursor=evidence_cursor,
                        updated_at_ms=text.now_ms(),
                    )
                )
                return
            row.recall_cursor = max(row.recall_cursor, recall_cursor)
            row.evidence_cursor = evidence_cursor
            row.updated_at_ms = text.now_ms()

    async def evidence_sources(
        self, channel_id: int, after_rowid: int, limit: int
    ) -> tuple[tuple[int, str, int, int, int], ...]:
        """Read one channel's evidence page as rowid, memory, seq and message ID."""
        async with self._gate.read() as session:
            rows = await session.execute(
                text_sql(
                    "SELECT rowid, memory_id, channel_id, seq, message_id "
                    "FROM memory_evidence WHERE channel_id = :channel "
                    "AND rowid > :after ORDER BY rowid LIMIT :limit"
                ),
                {"channel": channel_id, "after": after_rowid, "limit": limit},
            )
            return tuple(
                (int(row[0]), str(row[1]), int(row[2]), int(row[3]), int(row[4]))
                for row in rows
            )

    async def _successors(
        self, session: AsyncSession, *roots: MemoryItemRow
    ) -> tuple[MemoryItemRow, ...]:
        """Collect the target and every downstream item of its supersedes chain."""
        result: dict[str, MemoryItemRow] = {row.id: row for row in roots}
        pending = [row.id for row in roots]
        while pending:
            current = pending.pop()
            children = tuple(
                await session.scalars(
                    select(MemoryItemRow).where(MemoryItemRow.supersedes_id == current)
                )
            )
            for child in children:
                if child.id in result:
                    continue
                result[child.id] = child
                pending.append(child.id)
        return tuple(result.values())

    async def _erase_rows(
        self,
        session: AsyncSession,
        rows: tuple[MemoryItemRow, ...],
        actor: str,
        reason: str,
    ) -> None:
        """Clear content and derived data while retaining the erased skeleton."""
        identities = tuple(row.id for row in rows)
        if not identities:
            return
        for row in rows:
            row.assertion = ""
            row.lexical_terms = "{}"
            row.token_count = 0
            row.lifecycle = "erased"
            row.updated_at_ms = text.now_ms()
        await session.execute(
            delete(MemoryEvidenceRow).where(MemoryEvidenceRow.memory_id.in_(identities))
        )
        await session.execute(
            delete(MemoryVectorRow).where(MemoryVectorRow.memory_id.in_(identities))
        )
        session.add(
            MemoryAuditRow(
                id=uuid4().hex,
                memory_id=identities[0],
                action="erase",
                actor=actor[:256],
                idempotency_key=None,
                detail=json.dumps(
                    {"reason": reason, "items": len(identities)},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                created_at_ms=text.now_ms(),
            )
        )

    async def _lock(
        self,
        session: AsyncSession,
        kind: str,
        key: str,
        actor: str,
        reason: str,
    ) -> None:
        """Insert one idempotent permanent exclusion lock."""
        existing = await session.get(MemoryTombstoneRow, (kind, key))
        if existing is not None:
            return
        session.add(
            MemoryTombstoneRow(
                target_kind=kind,
                target_key=key[:1024],
                actor=actor[:256],
                reason=reason,
                created_at_ms=text.now_ms(),
            )
        )

    async def read(self, identity: str, context: AccessContext) -> MemoryItem | None:
        """Read one visible item with its evidence under the current audience."""
        async with self._gate.read() as session:
            row = await session.get(MemoryItemRow, identity)
            if row is None or not visible(row, context):
                return None
            evidence = await evidence_for(session, identity)
            item = project(row, evidence)
            expired = (
                row.valid_until_ms is not None and row.valid_until_ms < text.now_ms()
            )
            return item.model_copy(
                update={
                    "historical": row.currency != "current"
                    or row.access == "archived"
                    or expired
                }
            )

    async def administration_list(
        self, *, after: str | None = None, limit: int = 50
    ) -> MemoryPage:
        """Read one deterministic operator page of present items."""
        if not 1 <= limit <= MAX_ADMIN_PAGE:
            message = "记忆分页数量无效"
            raise MemoryOperationError(message)
        query = select(MemoryItemRow).where(MemoryItemRow.lifecycle == "present")
        if after is not None:
            query = query.where(MemoryItemRow.id > after)
        async with self._gate.read() as session:
            rows = tuple(
                await session.scalars(query.order_by(MemoryItemRow.id).limit(limit + 1))
            )
            page = rows[:limit]
            evidence: dict[str, Sequence[MemoryEvidenceRow]] = {
                row.id: await evidence_for(session, row.id) for row in page
            }
        return MemoryPage(
            items=tuple(project(row, evidence[row.id]) for row in page),
            next_after=page[-1].id if len(rows) > limit and page else None,
        )

    async def audit_reject(
        self,
        actor: str,
        status: MemoryReceiptStatus,
        reason: str,
        *,
        memory_id: str | None = None,
    ) -> MemoryWriteReceipt:
        """Retain one rejected write for observability without changing memory."""
        async with self._gate.write() as session:
            await self._audit(
                session,
                action="reject",
                actor=actor,
                memory_id=memory_id,
                idempotency_key=None,
                detail={"status": status, "reason": reason[:512]},
            )
        return MemoryWriteReceipt(status=status, reason=reason)

    async def _commit(
        self,
        plan: PreparedWrite,
        *,
        run_id: str,
        actor: str,
        target: str | None,
        context: AccessContext,
        embedding: MemoryEmbedding | None,
    ) -> MemoryWriteReceipt:
        """Commit a create plan inside one serialized transaction."""
        del target
        async with self._gate.write() as session:
            key = _evidence_key(
                run_id, "create", plan.subject, plan.assertion, plan.evidence
            )
            replay = await self._replay(session, key)
            if replay is not None:
                return replay
            erased = await self._assert_not_tombstoned(
                session, None, plan.evidence, plan.subject
            )
            if erased:
                return await self._reject(
                    session,
                    actor,
                    Rejection("rejected_erased", "记忆目标或来源已被永久擦除"),
                )
            duplicate, dedupe_skipped = await self._duplicate(
                session, plan, context, embedding
            )
            if duplicate is not None:
                await self._audit(
                    session,
                    action="reject",
                    actor=actor,
                    memory_id=duplicate.identity,
                    idempotency_key=None,
                    detail={"status": "rejected_duplicate"},
                )
                return MemoryWriteReceipt(
                    status="rejected_duplicate",
                    reason="同主体同范围内已有高度相似的有效记忆",
                    conflict=duplicate,
                    next="如属状态更新，请用 intent=supersede 并指定 target_memory_id",
                )
            return await self._insert(
                session,
                plan,
                actor=actor,
                target=None,
                idempotency_key=key,
                embedding=embedding,
                dedupe_skipped=embedding is None or dedupe_skipped,
            )

    async def _insert(
        self,
        session: AsyncSession,
        plan: PreparedWrite,
        *,
        actor: str,
        target: MemoryItemRow | None,
        idempotency_key: str,
        embedding: MemoryEmbedding | None,
        dedupe_skipped: bool = False,
    ) -> MemoryWriteReceipt:
        """Insert one item and its evidence after the caller's version checks."""
        key = idempotency_key
        target_id = target.id if target is not None else None
        terms, token_count = text.projection(plan.assertion, self._tokenizer)
        row = MemoryItemRow(
            id=uuid4().hex,
            subject_platform=plan.subject.platform,
            subject_bot=plan.subject.bot,
            subject_id=plan.subject.id,
            subject_kind=plan.subject.kind,
            speaker_platform=plan.speaker.platform if plan.speaker else None,
            speaker_bot=plan.speaker.bot if plan.speaker else None,
            speaker_id=plan.speaker.id if plan.speaker else None,
            attribution=plan.attribution,
            assertion=plan.assertion,
            lexical_terms=text.dump_terms(terms),
            token_count=token_count,
            lexical_version=text.MEMORY_LEXICAL_VERSION,
            scope=plan.scope,
            channel_id=plan.channel_id,
            audience=plan.audience,
            asserted_at_ms=plan.asserted_at_ms,
            valid_from_ms=plan.valid_from_ms,
            valid_until_ms=plan.valid_until_ms,
            recorded_at_ms=plan.recorded_at_ms,
            currency="current",
            access="active",
            lifecycle="present",
            supersedes_id=target_id,
            created_at_ms=plan.recorded_at_ms,
            updated_at_ms=plan.recorded_at_ms,
        )
        session.add(row)
        await session.flush()
        if embedding is not None:
            session.add(
                MemoryVectorRow(
                    memory_id=row.id,
                    model_id=embedding.model_id,
                    dims=embedding.dimensions,
                    vector=embedding.vector,
                )
            )
        if target is not None:
            target.currency = "superseded"
            target.updated_at_ms = max(target.updated_at_ms, plan.recorded_at_ms)
        for ordinal, source in enumerate(plan.evidence):
            session.add(
                MemoryEvidenceRow(
                    memory_id=row.id,
                    ordinal=ordinal,
                    channel_id=source.message.channel_id,
                    message_id=source.message.id,
                    seq=source.message.seq,
                    excerpt=source.excerpt,
                )
            )
        await self._audit(
            session,
            action="supersede" if target is not None else "create",
            actor=actor,
            memory_id=row.id,
            idempotency_key=key,
            detail={
                "subject_kind": plan.subject.kind,
                "scope": plan.scope,
                "audience": plan.audience,
                "evidence": len(plan.evidence),
                "supersedes": target_id,
            },
        )
        return MemoryWriteReceipt(
            status="committed",
            memory_id=row.id,
            dedupe_skipped=dedupe_skipped,
        )

    async def _duplicate(  # noqa: C901, PLR0911 - explicit rejection exits.
        self,
        session: AsyncSession,
        plan: PreparedWrite,
        context: AccessContext,
        embedding: MemoryEmbedding | None,
    ) -> tuple[MemoryConflict | None, bool]:
        """Find one same-subject conflict and disclose skipped vector comparison."""
        if embedding is None:
            return None, True
        rows = tuple(
            await session.scalars(
                select(MemoryItemRow).where(
                    MemoryItemRow.subject_platform == plan.subject.platform,
                    MemoryItemRow.subject_bot == plan.subject.bot,
                    MemoryItemRow.subject_id == plan.subject.id,
                    MemoryItemRow.scope == plan.scope,
                    MemoryItemRow.attribution == plan.attribution,
                    MemoryItemRow.currency == "current",
                    MemoryItemRow.lifecycle == "present",
                )
            )
        )
        if not rows:
            return None, False
        vectors = tuple(
            await session.scalars(
                select(MemoryVectorRow).where(
                    MemoryVectorRow.memory_id.in_(tuple(row.id for row in rows)),
                    MemoryVectorRow.model_id == embedding.model_id,
                    MemoryVectorRow.dims == embedding.dimensions,
                )
            )
        )
        if not vectors:
            return None, True
        try:
            import numpy as np
        except ImportError:
            return None, True
        claim = np.frombuffer(embedding.vector, dtype=np.float32)
        claim_norm = float(np.linalg.norm(claim))
        if claim_norm == 0:
            return None, True
        closest: tuple[float, MemoryItemRow] | None = None
        by_id = {row.id: row for row in rows}
        for vector in vectors:
            value = np.frombuffer(vector.vector, dtype=np.float32)
            norm = float(np.linalg.norm(value))
            if norm == 0 or value.shape != claim.shape:
                continue
            similarity = float(np.dot(claim, value) / (claim_norm * norm))
            if similarity < DEDUPE_THRESHOLD:
                continue
            row = by_id[vector.memory_id]
            if closest is None or similarity > closest[0]:
                closest = (similarity, row)
        if closest is None:
            return None, len(vectors) < len(rows)
        row = closest[1]
        if visible(row, context):
            return (
                MemoryConflict(
                    identity=row.id,
                    assertion=row.assertion,
                    asserted_at_ms=row.asserted_at_ms,
                ),
                False,
            )
        return MemoryConflict(identity=row.id), False

    async def _validate_chain(
        self, session: AsyncSession, target: MemoryItemRow
    ) -> Rejection | None:
        """Reject cycles and chains deeper than the bounded version limit."""
        seen = {target.id}
        current = target
        depth = 1
        while current.supersedes_id is not None:
            depth += 1
            if depth > MAX_SUPERSEDE_DEPTH:
                return Rejection("rejected_conflict", "替代链超过深度上限")
            parent = await session.get(MemoryItemRow, current.supersedes_id)
            if parent is None:
                return Rejection("rejected_conflict", "替代链引用不存在的记忆")
            if parent.id in seen:
                return Rejection("rejected_conflict", "替代链存在循环")
            seen.add(parent.id)
            current = parent
        return None

    async def _assert_not_tombstoned(
        self,
        session: AsyncSession,
        target_id: str | None,
        evidence: tuple[SourceMessage, ...] | None,
        subject: MemorySubject,
    ) -> bool:
        """Return whether any memory, source or subject exclusion lock exists."""
        keys = [("subject", subject.key)]
        if target_id is not None:
            keys.append(("memory", target_id))
        keys.extend(
            ("source", text.source_key(source.message.ref)) for source in evidence or ()
        )
        rows = await session.scalars(
            select(MemoryTombstoneRow).where(
                MemoryTombstoneRow.target_kind.in_(sorted({kind for kind, _ in keys})),
                MemoryTombstoneRow.target_key.in_(sorted({key for _, key in keys})),
            )
        )
        found = {(row.target_kind, row.target_key) for row in rows}
        return any(key in found for key in keys)

    async def _replay(
        self, session: AsyncSession, idempotency_key: str | None
    ) -> MemoryWriteReceipt | None:
        """Return the existing memory identity for an identical committed intent."""
        if idempotency_key is None:
            return None
        row = await session.scalar(
            select(MemoryAuditRow).where(
                MemoryAuditRow.idempotency_key == idempotency_key
            )
        )
        if row is None:
            return None
        return MemoryWriteReceipt(status="committed", memory_id=row.memory_id)

    async def _reject(
        self,
        session: AsyncSession,
        actor: str,
        rejection: Rejection,
        *,
        memory_id: str | None = None,
    ) -> MemoryWriteReceipt:
        """Write one rejection audit row and return its synchronized outcome."""
        await self._audit(
            session,
            action="reject",
            actor=actor,
            memory_id=memory_id,
            idempotency_key=None,
            detail={"status": rejection.status, "reason": rejection.reason[:512]},
        )
        return MemoryWriteReceipt(
            status=rejection.status,
            reason=rejection.reason,
            conflict=rejection.conflict,
        )

    async def _audit(
        self,
        session: AsyncSession,
        *,
        action: MemoryAuditAction,
        actor: str,
        memory_id: str | None,
        idempotency_key: str | None,
        detail: dict[str, object],
    ) -> None:
        """Append one bounded audit row without assertion or evidence bodies."""
        session.add(
            MemoryAuditRow(
                id=uuid4().hex,
                memory_id=memory_id,
                action=action,
                actor=actor[:256],
                idempotency_key=idempotency_key,
                detail=json.dumps(detail, ensure_ascii=False, sort_keys=True),
                created_at_ms=text.now_ms(),
            )
        )


def visible(row: MemoryItemRow, context: AccessContext) -> bool:
    """Apply the same audience predicate used by read queries to one row."""
    if row.lifecycle != "present":
        return False
    if row.scope == "conversation":
        return row.channel_id == context.channel.id and row.audience == "conversation"
    if context.channel.kind == "private":
        return row.audience in {"private", "groups"} and (
            row.subject_id == context.channel.target
            or row.subject_id in {subject.id for subject in context.speakers}
        )
    if row.audience == "groups":
        if context.members is None:
            return row.subject_id in {subject.id for subject in context.speakers}
        key = (row.subject_platform, row.subject_bot, row.subject_id)
        return key in {
            (subject.platform, subject.bot, subject.id) for subject in context.members
        }
    return False


def subject_key(row: MemoryItemRow) -> str:
    """Return the durable key for one stored subject."""
    return f"{row.subject_platform}:{row.subject_bot}:{row.subject_id}"


def project(
    row: MemoryItemRow, evidence: Sequence[MemoryEvidenceRow] = ()
) -> MemoryItem:
    """Detach one stored item and its ordered evidence without exposing ORM state."""
    speaker = (
        MemorySubject(
            platform=row.speaker_platform,
            bot=row.speaker_bot,
            id=row.speaker_id,
        )
        if row.speaker_platform is not None
        and row.speaker_bot is not None
        and row.speaker_id is not None
        else None
    )
    return MemoryItem(
        id=row.id,
        subject=_subject(row),
        speaker=speaker,
        attribution=cast("MemoryAttribution", row.attribution),
        assertion=row.assertion,
        scope=cast("MemoryScope", row.scope),
        channel_id=row.channel_id,
        audience=cast("MemoryAudience", row.audience),
        asserted_at_ms=row.asserted_at_ms,
        valid_from_ms=row.valid_from_ms,
        valid_until_ms=row.valid_until_ms,
        recorded_at_ms=row.recorded_at_ms,
        currency=cast("MemoryCurrency", row.currency),
        access=cast("MemoryAccessState", row.access),
        lifecycle=cast("MemoryLifecycle", row.lifecycle),
        supersedes_id=row.supersedes_id,
        created_at_ms=row.created_at_ms,
        updated_at_ms=row.updated_at_ms,
        evidence=tuple(
            MemoryEvidence(
                reference=MessageRef(
                    id=item.message_id,
                    channel_id=item.channel_id,
                    seq=item.seq,
                ),
                excerpt=item.excerpt,
            )
            for item in sorted(evidence, key=lambda value: value.ordinal)
        ),
    )


async def evidence_for(
    session: AsyncSession, identity: str
) -> tuple[MemoryEvidenceRow, ...]:
    """Read ordered evidence rows for one item inside a caller's session."""
    rows = await session.scalars(
        select(MemoryEvidenceRow)
        .where(MemoryEvidenceRow.memory_id == identity)
        .order_by(MemoryEvidenceRow.ordinal)
    )
    return tuple(rows)


def _subject(row: MemoryItemRow) -> MemorySubject:
    """Project the stored subject columns into their detached value."""
    return MemorySubject(
        platform=row.subject_platform,
        bot=row.subject_bot,
        id=row.subject_id,
        kind=cast("MemorySubjectKind", row.subject_kind),
    )


def _human(message: Message) -> bool:
    """Require one verified inbound human message for retract authority."""
    return (
        message.direction == "in"
        and message.sender_kind == "user"
        and not message.sender_bot_confirmed
        and message.origin.kind in {"human", "unknown"}
    )


def _evidence_key(
    run_id: str,
    intent: str,
    subject: MemorySubject,
    assertion: str,
    evidence: Iterable[SourceMessage],
) -> str:
    """Build a durable idempotency key from intent identity and evidence."""
    return text.idempotency_key(
        run_id,
        intent,
        subject,
        assertion,
        (source.message.ref for source in evidence),
    )
