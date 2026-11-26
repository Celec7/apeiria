"""Persist model intents and idempotent settlement through the shared write gate."""

import asyncio
import time
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, Protocol
from uuid import uuid4

from sqlalchemy import and_, delete, func, or_, select

from apeiria.db import DbWriteGate
from apeiria.db.models import ModelAttemptRow, ModelCallRow, ModelDailyRow
from apeiria.models.ledger._parse import COST_STATUS, LEVEL, STATUS
from apeiria.models.ledger.types import (
    Attempt,
    AttemptStart,
    Call,
    CallDetail,
    CallFilters,
    CallPage,
    DailyFilters,
    DailyPage,
    DailyRecord,
    Status,
)
from apeiria.models.pricing.book import CostEstimate
from apeiria.models.types import ModelError, ModelRef, Usage

_MAX_PRUNE_BATCH = 2000


class _Attribution(Protocol):
    """Describe the safe identity shared by generation and calculation requests."""

    @property
    def model(self) -> ModelRef:
        """Identify the selected model without exposing request content."""

    @property
    def caller(self) -> str:
        """Identify the owning application capability."""

    @property
    def purpose(self) -> str:
        """Identify the stable operation class for accounting."""


class Records:
    """Own model accounting independently from Harness execution materials."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind the application write gate and fixed aggregation timezone."""
        self._gate = gate

    async def begin(
        self, request: _Attribution, upstream: str, config_hash: str
    ) -> str:
        """Commit one logical intent before any supplier request can start."""
        identity = uuid4().hex
        async with self._gate.write() as session:
            session.add(
                ModelCallRow(
                    id=identity,
                    supplier=request.model.supplier,
                    model=request.model.model,
                    upstream_model=upstream,
                    caller=request.caller,
                    purpose=request.purpose,
                    config_hash=config_hash,
                    started_at_ms=time.time_ns() // 1_000_000,
                    status="running",
                    usage={},
                )
            )
        return identity

    async def attempt(self, call_id: str, number: int) -> AttemptStart:
        """Commit one attempt before its actual external request."""
        identity = uuid4().hex
        started_at_ms = time.time_ns() // 1_000_000
        async with self._gate.write() as session:
            call = await session.get(ModelCallRow, call_id)
            if call is None or call.status != "running":
                message = "模型调用不存在或已经结算，不能新增请求"
                raise ModelError("record_conflict", message, call_id=call_id)
            session.add(
                ModelAttemptRow(
                    id=identity,
                    call_id=call_id,
                    number=number,
                    started_at_ms=started_at_ms,
                    status="running",
                    usage={},
                )
            )
        return AttemptStart(id=identity, started_at_ms=started_at_ms)

    async def settle(
        self,
        identity: str,
        status: Status,
        *,
        attempt: bool = False,
        usage: Usage = Usage(),
        cost: CostEstimate | None = None,
        error_code: str | None = None,
        request_id: str | None = None,
    ) -> None:
        """Atomically settle an intent and aggregate, rejecting conflicting repeats."""
        if status == "running":
            message = "结算必须使用终态"
            raise ModelError("record_conflict", message)
        values = usage.model_dump()
        estimate = (
            cost
            if attempt and cost is not None
            else CostEstimate(status="unknown", reasons=("price_unavailable",))
            if attempt
            else None
        )
        async with self._gate.write() as session:
            row = await session.get(
                ModelAttemptRow if attempt else ModelCallRow, identity
            )
            if row is None:
                message = "模型调用记录不存在"
                raise ModelError("record_conflict", message)
            if row.status != "running":
                if (
                    row.status != status
                    or row.error_code != error_code
                    or row.usage != values
                    or (
                        isinstance(row, ModelAttemptRow)
                        and estimate is not None
                        and (
                            row.estimated_cost != estimate.amount
                            or row.cost_currency != estimate.currency
                            or row.cost_status != estimate.status
                            or row.price_snapshot != _estimate_snapshot(estimate)
                        )
                    )
                    or (
                        isinstance(row, ModelAttemptRow)
                        and row.request_id != request_id
                    )
                ):
                    message = "模型结算与已经保存的结果不一致"
                    raise ModelError("record_conflict", message)
                return
            row.status = status
            row.error_code = error_code
            row.usage = values
            ended_at_ms = time.time_ns() // 1_000_000
            row.ended_at_ms = ended_at_ms
            if isinstance(row, ModelAttemptRow):
                row.request_id = request_id
                assert estimate is not None
                row.estimated_cost = estimate.amount
                row.cost_currency = estimate.currency
                row.cost_status = estimate.status
                row.price_snapshot = _estimate_snapshot(estimate)
                call = await session.get(ModelCallRow, row.call_id)
                assert call is not None
            else:
                call = row
            day = (
                datetime.fromtimestamp(row.started_at_ms / 1000, UTC).date().isoformat()
            )
            key = (
                day,
                call.supplier,
                call.model,
                call.caller,
                call.purpose,
                status,
                "attempt" if attempt else "call",
            )
            elapsed = max(0, ended_at_ms - row.started_at_ms)
            daily = await session.get(ModelDailyRow, key)
            if daily is None:
                daily = ModelDailyRow(
                    **dict(
                        zip(
                            (
                                "day",
                                "supplier",
                                "model",
                                "caller",
                                "purpose",
                                "status",
                                "level",
                            ),
                            key,
                            strict=True,
                        )
                    ),
                    count=0,
                    usage={},
                    cost={},
                    elapsed_ms=0,
                    minimum_ms=elapsed,
                    maximum_ms=elapsed,
                )
                session.add(daily)
            daily.count += 1
            daily.elapsed_ms += elapsed
            daily.minimum_ms = min(daily.minimum_ms, elapsed)
            daily.maximum_ms = max(daily.maximum_ms, elapsed)
            totals = dict(daily.usage)
            for field, value in values.items():
                total, unknown = totals.get(field, [0, 0])
                totals[field] = [total + (value or 0), unknown + (value is None)]
            daily.usage = totals
            if attempt and estimate is not None:
                daily.cost = _add_cost(daily.cost, estimate)

    async def recover(self) -> None:
        """Settle interrupted intents without repeating their external requests."""
        async with self._gate.read() as session:
            attempts = list(
                await session.scalars(
                    select(ModelAttemptRow.id).where(
                        ModelAttemptRow.status == "running"
                    )
                )
            )
            calls = list(
                await session.scalars(
                    select(ModelCallRow.id).where(ModelCallRow.status == "running")
                )
            )
        for identity in attempts:
            await self.settle(identity, "interrupted", attempt=True)
        for identity in calls:
            await self.settle(identity, "interrupted")

    async def get(self, identity: str) -> Call | None:
        """Read safe call state without returning any request or response content."""
        async with self._gate.read() as session:
            row = await session.get(ModelCallRow, identity)
            if row is None:
                return None
            attempts = list(
                await session.scalars(
                    select(ModelAttemptRow).where(ModelAttemptRow.call_id == identity)
                )
            )
            return _call_value(row, attempts)

    async def detail(self, identity: str) -> CallDetail | None:
        """Read one safe call, its config fingerprint and ordered attempts."""
        async with self._gate.read() as session:
            row = await session.get(ModelCallRow, identity)
            if row is None:
                return None
            attempts = list(
                await session.scalars(
                    select(ModelAttemptRow)
                    .where(ModelAttemptRow.call_id == identity)
                    .order_by(ModelAttemptRow.number)
                )
            )
            call = _call_value(row, attempts)
            return CallDetail(
                call=call,
                config_hash=row.config_hash,
                attempts=tuple(_attempt_value(item) for item in attempts),
            )

    async def list_calls(
        self,
        filters: CallFilters = CallFilters(),
    ) -> CallPage:
        """Read bounded call summaries using a stable descending keyset cursor."""
        async with self._gate.read() as session:
            statement = select(ModelCallRow)
            if filters.started_after_ms is not None:
                statement = statement.where(
                    ModelCallRow.started_at_ms >= filters.started_after_ms
                )
            if filters.started_before_ms is not None:
                statement = statement.where(
                    ModelCallRow.started_at_ms <= filters.started_before_ms
                )
            if filters.supplier is not None:
                statement = statement.where(ModelCallRow.supplier == filters.supplier)
            if filters.model is not None:
                statement = statement.where(ModelCallRow.model == filters.model)
            if filters.status is not None:
                statement = statement.where(ModelCallRow.status == filters.status)
            if filters.before_started_at_ms is not None:
                before_ms = filters.before_started_at_ms
                before_id = filters.before_id
                assert before_id is not None
                statement = statement.where(
                    or_(
                        ModelCallRow.started_at_ms < before_ms,
                        and_(
                            ModelCallRow.started_at_ms == before_ms,
                            ModelCallRow.id < before_id,
                        ),
                    )
                )
            rows = list(
                await session.scalars(
                    statement.order_by(
                        ModelCallRow.started_at_ms.desc(), ModelCallRow.id.desc()
                    ).limit(filters.limit + 1)
                )
            )
            has_more = len(rows) > filters.limit
            rows = rows[: filters.limit]
            attempts = (
                list(
                    await session.scalars(
                        select(ModelAttemptRow)
                        .where(ModelAttemptRow.call_id.in_([row.id for row in rows]))
                        .order_by(ModelAttemptRow.number)
                    )
                )
                if rows
                else []
            )
            grouped: dict[str, list[ModelAttemptRow]] = {}
            for attempt in attempts:
                grouped.setdefault(attempt.call_id, []).append(attempt)
            next_row = rows[-1] if has_more and rows else None
            return CallPage(
                items=tuple(_call_value(row, grouped.get(row.id, [])) for row in rows),
                next_started_at_ms=next_row.started_at_ms if next_row else None,
                next_id=next_row.id if next_row else None,
            )

    async def daily(
        self,
        filters: DailyFilters,
    ) -> DailyPage:
        """Read retained daily aggregates for one bounded ISO-date range."""
        conditions = [
            ModelDailyRow.day >= filters.start_day.isoformat(),
            ModelDailyRow.day <= filters.end_day.isoformat(),
        ]
        for column, value in (
            (ModelDailyRow.supplier, filters.supplier),
            (ModelDailyRow.model, filters.model),
            (ModelDailyRow.caller, filters.caller),
            (ModelDailyRow.purpose, filters.purpose),
            (ModelDailyRow.status, filters.status),
            (ModelDailyRow.level, filters.level),
        ):
            if value is not None:
                conditions.append(column == value)
        async with self._gate.read() as session:
            total = int(
                await session.scalar(
                    select(func.count()).select_from(ModelDailyRow).where(*conditions)
                )
                or 0
            )
            rows = list(
                await session.scalars(
                    select(ModelDailyRow)
                    .where(*conditions)
                    .order_by(
                        ModelDailyRow.day.desc(),
                        ModelDailyRow.supplier,
                        ModelDailyRow.model,
                        ModelDailyRow.caller,
                        ModelDailyRow.purpose,
                        ModelDailyRow.level,
                        ModelDailyRow.status,
                    )
                    .limit(filters.limit)
                    .offset(filters.offset)
                )
            )
            return DailyPage(
                items=tuple(
                    DailyRecord(
                        day=row.day,
                        supplier=row.supplier,
                        model=row.model,
                        caller=row.caller,
                        purpose=row.purpose,
                        status=STATUS.validate_python(row.status),
                        level=LEVEL.validate_python(row.level),
                        count=row.count,
                        usage={key: tuple(value) for key, value in row.usage.items()},
                        cost=row.cost,
                        elapsed_ms=row.elapsed_ms,
                        minimum_ms=row.minimum_ms,
                        maximum_ms=row.maximum_ms,
                    )
                    for row in rows
                ),
                total=total,
                offset=filters.offset,
                limit=filters.limit,
            )

    async def prune_expired(
        self, *, ended_before_ms: int, batch_size: int = 500
    ) -> int:
        """Delete only settled details whose daily facts committed with them.

        Daily aggregates are immutable under pruning. Each bounded batch deletes
        attempts before calls in one write transaction, so a failed batch remains
        available for the next maintenance pass.
        """
        if not 1 <= batch_size <= _MAX_PRUNE_BATCH:
            message = "明细清理批次必须在 1 到 2000 条之间"
            raise ValueError(message)
        removed = 0
        while True:
            active_attempt = select(ModelAttemptRow.id).where(
                ModelAttemptRow.call_id == ModelCallRow.id,
                or_(
                    ModelAttemptRow.status == "running",
                    ModelAttemptRow.ended_at_ms.is_(None),
                ),
            )
            async with self._gate.write() as session:
                call_ids = list(
                    await session.scalars(
                        select(ModelCallRow.id)
                        .where(
                            ModelCallRow.ended_at_ms.is_not(None),
                            ModelCallRow.ended_at_ms < ended_before_ms,
                            ModelCallRow.status != "running",
                            ~active_attempt.exists(),
                        )
                        .order_by(ModelCallRow.ended_at_ms, ModelCallRow.id)
                        .limit(batch_size)
                    )
                )
                if call_ids:
                    await session.execute(
                        delete(ModelAttemptRow).where(
                            ModelAttemptRow.call_id.in_(call_ids)
                        )
                    )
                    await session.execute(
                        delete(ModelCallRow).where(ModelCallRow.id.in_(call_ids))
                    )
            removed += len(call_ids)
            if len(call_ids) < batch_size:
                return removed
            await asyncio.sleep(0)


def _estimate_snapshot(estimate: CostEstimate) -> dict:
    """Persist source facts with the reason why an estimate is incomplete."""
    return estimate.snapshot | {"estimate_reasons": list(estimate.reasons)}


def _call_value(row: ModelCallRow, attempts: list[ModelAttemptRow]) -> Call:
    """Build a safe call projection from a detached row and its attempts."""
    cost = _call_cost(attempts)
    return Call(
        id=row.id,
        supplier=row.supplier,
        model=row.model,
        upstream_model=row.upstream_model,
        caller=row.caller,
        purpose=row.purpose,
        status=STATUS.validate_python(row.status),
        started_at_ms=row.started_at_ms,
        ended_at_ms=row.ended_at_ms,
        error_code=row.error_code,
        usage=Usage.model_validate(row.usage),
        estimated_cost=cost[0],
        cost_currency=cost[1],
        cost_status=cost[2],
        attempt_count=len(attempts),
    )


def _attempt_value(row: ModelAttemptRow) -> Attempt:
    """Build a safe per-request projection without serializing ORM objects."""
    return Attempt(
        id=row.id,
        number=row.number,
        status=STATUS.validate_python(row.status),
        started_at_ms=row.started_at_ms,
        ended_at_ms=row.ended_at_ms,
        error_code=row.error_code,
        request_id=row.request_id,
        usage=Usage.model_validate(row.usage),
        estimated_cost=row.estimated_cost,
        cost_currency=row.cost_currency,
        cost_status=COST_STATUS.validate_python(row.cost_status),
        price_snapshot=row.price_snapshot,
    )


def _add_cost(totals: dict, estimate: CostEstimate) -> dict:
    """Aggregate attempt estimates and completeness counts by currency."""
    values = {key: dict(value) for key, value in totals.items()}
    key = estimate.currency or "unknown"
    bucket = values.setdefault(
        key,
        {"amount": "0", "complete": 0, "partial": 0, "unknown": 0},
    )
    if estimate.amount is not None:
        try:
            amount = Decimal(bucket["amount"]) + Decimal(estimate.amount)
        except InvalidOperation, TypeError, ValueError:
            amount = Decimal(estimate.amount)
        bucket["amount"] = _money(amount)
    bucket[estimate.status] += 1
    return values


def _call_cost(
    attempts: list[ModelAttemptRow],
) -> tuple[str | None, str | None, Literal["complete", "partial", "unknown"]]:
    """Summarize billable attempt estimates without counting the logical call again."""
    if not attempts:
        return None, None, "unknown"
    currencies = {row.cost_currency for row in attempts if row.cost_currency}
    if len(currencies) > 1:
        return None, None, "unknown"
    known = [row.estimated_cost for row in attempts if row.estimated_cost is not None]
    amount = (
        _money(sum((Decimal(value) for value in known), Decimal(0))) if known else None
    )
    complete = all(row.cost_status == "complete" for row in attempts)
    status = "complete" if complete else "partial" if amount is not None else "unknown"
    return amount, next(iter(currencies), None), status


def _money(value: Decimal) -> str:
    """Format aggregate decimal money without binary float conversion."""
    return "0" if not value else format(value.normalize(), "f")
