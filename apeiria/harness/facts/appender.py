"""Publish run-scoped execution facts inside the caller's write transaction."""

from typing import TYPE_CHECKING

from sqlalchemy import select

from apeiria.db.models import AIEventRow, AIRunRow
from apeiria.harness.facts.eventlog import append
from apeiria.harness.types import (
    DeliveryObserved,
    Fact,
    HarnessError,
    ToolTaskCompleted,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = ["append_fact"]


async def append_fact(session: AsyncSession, run_id: str, key: str, fact: Fact) -> None:
    """Append one fact while the owning Run still accepts execution work.

    Late delivery and background-task observations are the only facts allowed
    after a Run reaches a terminal state.
    """
    row = await session.get(AIRunRow, run_id)
    if row is None:
        reason = "AI 执行不存在"
        raise HarnessError(reason)
    if row.status != "running" and not isinstance(
        fact, (DeliveryObserved, ToolTaskCompleted)
    ):
        reason = "AI 执行已经结束，不能继续写入执行事实"
        raise HarnessError(reason)
    if isinstance(fact, DeliveryObserved):
        previous = await session.scalars(
            select(AIEventRow.payload["status"]).where(
                AIEventRow.run_id == run_id,
                AIEventRow.payload["kind"].as_string() == "delivery.observed",
                AIEventRow.payload["outbound_id"].as_string() == fact.outbound_id,
            )
        )
        if any(
            status in {"sent", "failed"} and status != fact.status
            for status in previous
        ):
            reason = "平台观察不能覆盖已经确认的投递结果"
            raise HarnessError(reason)
    await append(session, row.channel_id, key, fact)
