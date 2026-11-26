"""Own per-channel participation choices as durable compact Harness facts."""

from typing import TYPE_CHECKING

from sqlalchemy import select

from apeiria.db import DbWriteGate
from apeiria.db.models import AIEventCheckpointRow, AIEventRow
from apeiria.harness.facts.eventlog.codec import decode
from apeiria.harness.facts.eventlog.store import _checkpoint, append
from apeiria.harness.types import (
    AttentionConfiguration,
    AttentionConfigured,
    AttentionConflictError,
    AttentionOverride,
    HarnessError,
)
from apeiria.messaging import ChannelDirectory, MessageError

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def _configuration(
    session: AsyncSession, channel_id: int
) -> AttentionConfiguration:
    """Read the latest resource fact rather than an independently mutable projection."""
    row = await session.scalar(
        select(AIEventRow)
        .where(
            AIEventRow.channel_id == channel_id,
            AIEventRow.payload["kind"].as_string() == "attention.configured",
        )
        .order_by(AIEventRow.seq.desc())
        .limit(1)
    )
    if row is None:
        checkpoint = await session.get(AIEventCheckpointRow, channel_id)
        if checkpoint is not None:
            return _checkpoint(checkpoint).attention
        return AttentionConfiguration(channel_id=channel_id)
    fact = decode(row).fact
    if not isinstance(fact, AttentionConfigured):
        raise HarnessError("会话参与配置的事实无效")
    return AttentionConfiguration(
        channel_id=channel_id, revision=fact.revision, overrides=fact.overrides
    )


class AttentionSettings:
    """Read and replace local overrides without creating a worker or model client."""

    def __init__(self, gate: DbWriteGate, messages: ChannelDirectory) -> None:
        """Bind existing persistence and the conversation identity owner."""
        self._gate = gate
        self._messages = messages

    async def get(self, channel_id: int) -> AttentionConfiguration:
        """Read one existing channel's explicit overrides or revision-zero following."""
        if channel_id < 1 or await self._messages.get_channel(channel_id) is None:
            raise MessageError("会话不存在")
        async with self._gate.read() as session:
            return await _configuration(session, channel_id)

    async def set(
        self, channel_id: int, overrides: AttentionOverride, *, expected_revision: int
    ) -> AttentionConfiguration:
        """Replace both nullable choices atomically at the revision the editor read."""
        if channel_id < 1 or await self._messages.get_channel(channel_id) is None:
            raise MessageError("会话不存在")
        proposal = AttentionOverride.model_validate(overrides.model_dump(mode="json"))
        async with self._gate.write() as session:
            current = await _configuration(session, channel_id)
            if current.revision != expected_revision:
                raise AttentionConflictError("会话参与设置已被修改，请重新读取")
            if current.overrides == proposal:
                return current
            fact = AttentionConfigured(
                revision=current.revision + 1, overrides=proposal
            )
            await append(session, channel_id, f"attention:config:{fact.revision}", fact)
            return AttentionConfiguration(
                channel_id=channel_id, revision=fact.revision, overrides=fact.overrides
            )
