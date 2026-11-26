"""Define persisted model ledger values and closed sets."""

from datetime import date
from typing import Any, Literal

from pydantic import Field, model_validator

from apeiria.models.types import Usage, Value

type Status = Literal[
    "running", "complete", "truncated", "filtered", "failed", "cancelled", "interrupted"
]
type Level = Literal["call", "attempt"]
type CostStatus = Literal["complete", "partial", "unknown"]

_MAX_CALL_PAGE = 100
_MAX_DAILY_PAGE = 1000


class CallFilters(Value):
    """Validate bounded filters for the call-history query."""

    limit: int = Field(default=50, ge=1, le=_MAX_CALL_PAGE)
    before_started_at_ms: int | None = Field(default=None, gt=0)
    before_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    started_after_ms: int | None = Field(default=None, ge=0)
    started_before_ms: int | None = Field(default=None, ge=0)
    supplier: str | None = Field(default=None, min_length=1, max_length=128)
    model: str | None = Field(default=None, min_length=1, max_length=256)
    status: Status | None = None

    @model_validator(mode="after")
    def cursor_is_complete(self) -> CallFilters:
        """Require both keyset components and a non-inverted time range."""
        if (self.before_started_at_ms is None) != (self.before_id is None):
            message = "调用记录游标必须同时包含时间和 ID"
            raise ValueError(message)
        if (
            self.started_after_ms is not None
            and self.started_before_ms is not None
            and self.started_after_ms > self.started_before_ms
        ):
            message = "调用开始时间范围无效"
            raise ValueError(message)
        return self


class DailyFilters(Value):
    """Validate bounded date and attribution filters for daily aggregates."""

    start_day: date
    end_day: date
    supplier: str | None = Field(default=None, min_length=1, max_length=128)
    model: str | None = Field(default=None, min_length=1, max_length=256)
    caller: str | None = Field(default=None, min_length=1, max_length=128)
    purpose: str | None = Field(default=None, min_length=1, max_length=64)
    status: Status | None = None
    level: Literal["call", "attempt"] | None = None
    limit: int = Field(default=500, ge=1, le=_MAX_DAILY_PAGE)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def date_range_is_forward(self) -> DailyFilters:
        """Reject inverted date ranges before reading the database."""
        if self.start_day > self.end_day:
            message = "统计开始日期不能晚于结束日期"
            raise ValueError(message)
        return self


class Call(Value):
    """Expose safe detached call facts rather than a live ORM record."""

    id: str
    supplier: str
    model: str
    upstream_model: str
    caller: str
    purpose: str
    status: Status
    started_at_ms: int
    ended_at_ms: int | None
    error_code: str | None
    usage: Usage
    estimated_cost: str | None
    cost_currency: str | None
    cost_status: CostStatus
    attempt_count: int = 0


class Attempt(Value):
    """Expose one supplier request without request or response content."""

    id: str
    number: int
    status: Status
    started_at_ms: int
    ended_at_ms: int | None
    error_code: str | None
    request_id: str | None
    usage: Usage
    estimated_cost: str | None
    cost_currency: str | None
    cost_status: CostStatus
    price_snapshot: dict[str, Any]


class CallDetail(Value):
    """Return a call and its ordered supplier attempts as detached facts."""

    call: Call
    config_hash: str
    attempts: tuple[Attempt, ...]


class CallPage(Value):
    """Return one stable keyset page of recent call summaries."""

    items: tuple[Call, ...]
    next_started_at_ms: int | None
    next_id: str | None


class DailyRecord(Value):
    """Expose one durable daily usage and cost aggregate."""

    day: str
    supplier: str
    model: str
    caller: str
    purpose: str
    status: Status
    level: Literal["call", "attempt"]
    count: int
    usage: dict[str, tuple[int, int]]
    cost: dict[str, dict[str, int | str]]
    elapsed_ms: int
    minimum_ms: int
    maximum_ms: int


class DailyPage(Value):
    """Return a bounded page of daily aggregates and its total row count."""

    items: tuple[DailyRecord, ...]
    total: int
    offset: int
    limit: int


class AttemptStart(Value):
    """Identify a durable supplier attempt and its persisted price-selection time."""

    id: str
    started_at_ms: int
