"""Store shared immutable execution content with explicit retention ownership."""

import hashlib
import json
import re
import time
from typing import TYPE_CHECKING, Literal

from pydantic import JsonValue
from sqlalchemy import delete, exists, select, update

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    AIContentRow,
    AIContentUseRow,
    AIContextRow,
    AIContextTurnRow,
    AIEventRow,
    AIRunObservationRow,
)
from apeiria.harness.types import ConversationContext, HarnessError, Value
from apeiria.messaging import MessageRef

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

MAX_CONTENT_BYTES = 16 * 1024 * 1024
FULL_WINDOW_MS = 72 * 60 * 60 * 1000


class Material(Value):
    """Return detached content or an explicit missing reference after expiry."""

    id: str
    format: str
    version: Literal[1] = 1
    value: dict[str, JsonValue]


class RunMaterialAccess(Value):
    """Keep an exact run-owned material's availability separate from its value."""

    state: Literal["available", "expired", "missing"]
    material: Material | None = None
    expires_at_ms: int | None = None


async def put(
    session: AsyncSession,
    owner_id: str,
    format_: str,
    value: dict[str, JsonValue],
    *,
    owner_kind: Literal["run", "attention", "context", "tool_task"] = "run",
) -> str:
    """Publish content and its hold inside the owning fact transaction.

    This writer is internal to Harness. It does not grant cross-capability access
    to a session or allow model-selected storage owners.
    """
    encoded = json.dumps(
        {"format": format_, "version": 1, "value": value},
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    ).encode()
    if len(encoded) > MAX_CONTENT_BYTES:
        reason = "执行材料超过单项存储限制，请缩减或分页读取内容"
        raise HarnessError(reason)
    identity = hashlib.sha256(encoded).hexdigest()
    row = await session.get(AIContentRow, identity)
    if row is None:
        session.add(
            AIContentRow(
                id=identity,
                format=format_,
                version=1,
                value=value,
                created_at_ms=time.time_ns() // 1_000_000,
            )
        )
        await session.flush()
    elif row.format != format_ or row.version != 1 or row.value != value:
        reason = "执行材料摘要与已保存内容不一致"
        raise HarnessError(reason)
    key = (identity, owner_kind, owner_id)
    if await session.get(AIContentUseRow, key) is None:
        session.add(
            AIContentUseRow(
                content_id=identity, owner_kind=owner_kind, owner_id=owner_id
            )
        )
    return identity


async def hold(
    session: AsyncSession, reference: str, owner_kind: str, owner_id: str
) -> None:
    """Add a separate lifetime hold to an existing immutable content value."""
    row = await session.get(AIContentRow, reference)
    if row is None:
        reason = "上下文引用的执行材料不存在"
        raise HarnessError(reason)
    key = (reference, owner_kind, owner_id)
    if await session.get(AIContentUseRow, key) is None:
        session.add(
            AIContentUseRow(
                content_id=reference, owner_kind=owner_kind, owner_id=owner_id
            )
        )


async def release_context(
    session: AsyncSession, channel_id: int, retained: tuple[str, ...]
) -> None:
    """Release replaced turn holds while preserving immutable run-owned copies."""
    owner_id = str(channel_id)
    rows = list(
        await session.scalars(
            select(AIContentUseRow).where(
                AIContentUseRow.owner_kind == "context",
                AIContentUseRow.owner_id == owner_id,
            )
        )
    )
    retained_set = set(retained)
    for row in rows:
        if row.content_id not in retained_set:
            await session.delete(row)
    for reference in retained_set:
        await hold(session, reference, "context", owner_id)


async def release_context_refs(
    session: AsyncSession,
    channel_id: int,
    generation: int,
    references: tuple[str, ...],
    retained: tuple[str, ...],
) -> None:
    """Release only dropped turn values no longer used by the active generation."""
    retained_set = set(retained)
    for reference in set(references) - retained_set:
        still_used = await session.scalar(
            select(AIContextTurnRow.content_id)
            .where(
                AIContextTurnRow.channel_id == channel_id,
                AIContextTurnRow.generation == generation,
                AIContextTurnRow.content_id == reference,
            )
            .limit(1)
        )
        if still_used is None:
            row = await session.get(
                AIContentUseRow, (reference, "context", str(channel_id))
            )
            if row is not None:
                await session.delete(row)


async def _read(
    gate: DbWriteGate, reference: str, owner_kind: str, owner_id: str
) -> Material | None:
    """Read one content value only through a currently valid explicit hold."""
    async with gate.read() as session:
        hold_row = await session.get(AIContentUseRow, (reference, owner_kind, owner_id))
        if hold_row is None or (
            hold_row.expires_at_ms is not None
            and hold_row.expires_at_ms <= time.time_ns() // 1_000_000
        ):
            return None
        row = await session.get(AIContentRow, reference)
        if row is None:
            return None
        encoded = json.dumps(
            {"format": row.format, "version": row.version, "value": row.value},
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
        if hashlib.sha256(encoded).hexdigest() != reference:
            reason = "执行材料内容与摘要不一致，已停止读取"
            raise HarnessError(reason)
        return Material.model_validate(
            {
                "id": row.id,
                "format": row.format,
                "version": row.version,
                "value": row.value,
            }
        )


async def expire(
    session: AsyncSession,
    owner_id: str,
    retention_at_ms: int | None,
    *,
    owner_kind: Literal["run", "attention"] = "run",
) -> None:
    """Set the owner window in the same transaction as its terminal fact."""
    deadline = retention_at_ms + FULL_WINDOW_MS if retention_at_ms is not None else None
    await session.execute(
        update(AIContentUseRow)
        .where(
            AIContentUseRow.owner_kind == owner_kind,
            AIContentUseRow.owner_id == owner_id,
        )
        .values(expires_at_ms=deadline)
    )


async def expire_tool_task(
    session: AsyncSession, task_id: str, completed_at_ms: int
) -> None:
    """Set an independent finite retention window after task settlement."""
    await session.execute(
        update(AIContentUseRow)
        .where(
            AIContentUseRow.owner_kind == "tool_task",
            AIContentUseRow.owner_id == task_id,
        )
        .values(expires_at_ms=completed_at_ms + FULL_WINDOW_MS)
    )


async def _purge_expired(session: AsyncSession, now_ms: int) -> None:
    """Release bodies but retain expiry evidence through the summary TTL."""
    await session.execute(
        delete(AIContentUseRow).where(
            AIContentUseRow.owner_kind.in_(("attention", "tool_task")),
            AIContentUseRow.expires_at_ms.is_not(None),
            AIContentUseRow.expires_at_ms <= now_ms,
        )
    )
    await session.execute(
        delete(AIContentUseRow).where(
            AIContentUseRow.owner_kind == "run",
            AIContentUseRow.expires_at_ms.is_not(None),
            AIContentUseRow.expires_at_ms <= now_ms,
            ~exists(
                select(AIRunObservationRow.run_id).where(
                    AIRunObservationRow.run_id == AIContentUseRow.owner_id,
                    AIRunObservationRow.expires_at_ms > now_ms,
                )
            ),
        )
    )
    await session.execute(
        delete(AIContentRow).where(
            ~exists(
                select(AIContentUseRow.content_id).where(
                    AIContentUseRow.content_id == AIContentRow.id
                )
            )
        )
    )


def attention_owner(channel_id: int, assessment_id: str) -> str:
    """Keep independent channel-scoped attention IDs from sharing a content hold."""
    return f"{channel_id}:{assessment_id}"


async def attention_age(
    session: AsyncSession,
    channel_id: int,
    assessment_id: str,
    before: int,
) -> int:
    """Read the last durable activity before recovery confirms interruption."""
    value = await session.scalar(
        select(AIEventRow.created_at_ms)
        .where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.seq < before,
            AIEventRow.payload["assessment_id"].as_string() == assessment_id,
        )
        .order_by(AIEventRow.seq.desc())
        .limit(1)
    )
    if value is None:
        raise HarnessError("关注机会缺少可核实的最后活动时间")
    return value


class Materials:
    """Read explicitly owned content without making it a permanent chat archive."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind a content owner without opening files, models or background tasks."""
        self._gate = gate

    async def get(self, run_id: str, reference: str) -> Material | None:
        """Require the run hold before exposing a value; a hash is not permission."""
        return await _read(self._gate, reference, "run", run_id)

    async def _inspect_run(self, run_id: str, reference: str) -> RunMaterialAccess:
        """Retain expiry evidence for Records while enforcing the exact run hold."""
        if (
            re.fullmatch(r"[0-9a-f]{32}", run_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", reference) is None
        ):
            raise HarnessError("执行材料引用无效")
        return await self._inspect_owned(reference, "run", run_id)

    async def _inspect_tool_task(
        self, task_id: str, reference: str
    ) -> RunMaterialAccess:
        """Read a background result under its independent task identity and TTL."""
        if (
            re.fullmatch(r"[0-9a-f]{32}", task_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", reference) is None
        ):
            raise HarnessError("后台任务材料引用无效")
        return await self._inspect_owned(reference, "tool_task", task_id)

    async def _inspect_owned(
        self, reference: str, owner_kind: str, owner_id: str
    ) -> RunMaterialAccess:
        """Read one validated material hold and retain its expiry evidence."""
        now = time.time_ns() // 1_000_000
        async with self._gate.read() as session:
            hold_row = await session.get(
                AIContentUseRow, (reference, owner_kind, owner_id)
            )
            if hold_row is None:
                return RunMaterialAccess(state="missing")
            if hold_row.expires_at_ms is not None and hold_row.expires_at_ms <= now:
                return RunMaterialAccess(
                    state="expired", expires_at_ms=hold_row.expires_at_ms
                )
            row = await session.get(AIContentRow, reference)
            if row is None:
                return RunMaterialAccess(
                    state="missing", expires_at_ms=hold_row.expires_at_ms
                )
            encoded = json.dumps(
                {"format": row.format, "version": row.version, "value": row.value},
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            ).encode()
            if hashlib.sha256(encoded).hexdigest() != reference:
                raise HarnessError("执行材料内容与摘要不一致，已停止读取")
            material = Material.model_validate(
                {
                    "id": row.id,
                    "format": row.format,
                    "version": row.version,
                    "value": row.value,
                }
            )
            return RunMaterialAccess(
                state="available",
                material=material,
                expires_at_ms=hold_row.expires_at_ms,
            )

    async def get_context(self, channel_id: int, reference: str) -> Material | None:
        """Read a context turn while its conversation still owns the material."""
        return await _read(self._gate, reference, "context", str(channel_id))

    async def get_attention(
        self, channel_id: int, assessment_id: str, reference: str
    ) -> Material | None:
        """Require the exact attention hold, even when another owner shares content."""
        return await _read(
            self._gate,
            reference,
            "attention",
            attention_owner(channel_id, assessment_id),
        )

    async def get_tool_task(self, task_id: str, reference: str) -> Material | None:
        """Read task-owned material independently from its originating Run."""
        return await _read(self._gate, reference, "tool_task", task_id)

    async def context_state(self, channel_id: int) -> ConversationContext:
        """Read the latest event-derived context projection or an empty baseline."""
        if channel_id < 1:
            reason = "上下文查询需要有效会话标识"
            raise HarnessError(reason)
        async with self._gate.read() as session:
            row = await session.get(AIContextRow, channel_id)
            if row is None:
                return ConversationContext(channel_id=channel_id)
            rows = tuple(
                await session.scalars(
                    select(AIContextTurnRow)
                    .where(
                        AIContextTurnRow.channel_id == channel_id,
                        AIContextTurnRow.generation == row.generation,
                    )
                    .order_by(AIContextTurnRow.ordinal)
                )
            )
            if len(rows) != row.turn_count:
                reason = "会话上下文索引不完整，不能跳过缺失的轮次"
                raise HarnessError(reason)
            if tuple(item.ordinal for item in rows) != tuple(
                range(1, row.turn_count + 1)
            ):
                reason = "会话上下文轮次顺序不连续，不能继续处理"
                raise HarnessError(reason)
            turns = tuple(item.content_id for item in rows)
            turn_sources = tuple(
                tuple(MessageRef.model_validate(value) for value in item.sources)
                for item in rows
            )
            return ConversationContext.model_validate(
                {
                    "channel_id": row.channel_id,
                    "mode": row.mode,
                    "generation": row.generation,
                    "revision": row.revision,
                    "cursor_id": row.cursor_id,
                    "cursor_seq": row.cursor_seq,
                    "persona_id": row.persona_id,
                    "discard_before_seq": row.discard_before_seq,
                    "turns": turns,
                    "represented": row.represented,
                    "outbound_ids": row.outbound_ids,
                    "turn_sources": turn_sources,
                }
            )
