"""Estimate attempt costs from immutable model price facts."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, cast

from pydantic import Field, JsonValue

from apeiria.models.pricing.rules import (
    HolidayLookup,
    effective_lane,
    resolve_multipliers,
)
from apeiria.models.types import Usage, Value

MAX_PRICING_BYTES = 65_536
_MILLION = Decimal(1_000_000)


class PriceBook(Value):
    """Capture one explicit supplier price source for a model attempt."""

    source: Literal["models.dev", "custom"]
    source_version: str | None = None
    currency: str | None = Field(default="USD", pattern=r"^[A-Z]{3}$")
    pricing: dict[str, JsonValue] | None = None
    stale: bool = False


class CostEstimate(Value):
    """Represent a complete, partial or unavailable local cost estimate."""

    status: Literal["complete", "partial", "unknown"]
    amount: str | None = None
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    reasons: tuple[str, ...] = ()
    snapshot: dict[str, JsonValue] = Field(default_factory=dict)


@dataclass
class _Charge:
    """Hold a known subtotal and whether its complete component is priced."""

    amount: Decimal = Decimal(0)
    known: bool = False
    complete: bool = True
    reasons: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _InputRates:
    """Hold normal and cache-specific prices for one input lane."""

    regular: Decimal | None
    cached: Decimal | None
    created: Decimal | None


def estimate_cost(
    price: PriceBook | None,
    usage: Usage,
    *,
    at: datetime,
    is_holiday: HolidayLookup | None = None,
) -> CostEstimate:
    """Estimate one attempt's cost without treating unknowns as zero.

    Args:
        price: Immutable source price captured for the configured supplier model.
        usage: Token counts reported by the supplier protocol.
        at: Persisted start time of the external request.
        is_holiday: Optional calendar lookup returning ``None`` when unavailable.

    Returns:
        A safe estimate and the exact price facts used to derive it. Rates follow
        models.dev's USD-per-million-token convention; unsupported billed units and
        unresolved conditions remain explicitly partial or unknown.
    """
    if price is None or price.pricing is None:
        return CostEstimate(status="unknown", reasons=("price_unavailable",))
    if at.tzinfo is None or at.utcoffset() is None:
        return CostEstimate(status="unknown", reasons=("time_unavailable",))
    try:
        encoded = _canonical_json(price.pricing)
    except TypeError, ValueError:
        return CostEstimate(status="unknown", reasons=("invalid_price_data",))
    if len(encoded) > MAX_PRICING_BYTES:
        return CostEstimate(status="unknown", reasons=("price_data_too_large",))
    return _estimate_known_price(price, usage, at.astimezone(UTC), is_holiday, encoded)


def _estimate_known_price(
    price: PriceBook,
    usage: Usage,
    at: datetime,
    is_holiday: HolidayLookup | None,
    encoded: bytes,
) -> CostEstimate:
    """Calculate a validated text price and preserve its immutable source facts."""
    digest = hashlib.sha256(encoded).hexdigest()
    snapshot: dict[str, JsonValue] = {
        "source": price.source,
        "source_version": price.source_version or digest,
        "pricing_hash": digest,
        "currency": price.currency,
        "priced_at": at.isoformat(),
        "pricing": price.pricing,
        "stale": price.stale,
    }
    if price.currency is None:
        return CostEstimate(
            status="unknown", reasons=("currency_unavailable",), snapshot=snapshot
        )
    pricing = _mapping(price.pricing)
    if pricing is None:
        return CostEstimate(
            status="unknown",
            currency=price.currency,
            reasons=("invalid_price_data",),
            snapshot=snapshot,
        )
    text_cost = _mapping(pricing.get("text"))
    if text_cost is None:
        return CostEstimate(
            status="unknown",
            currency=price.currency,
            reasons=("text_price_unavailable",),
            snapshot=snapshot,
        )

    reasons: set[str] = set()
    multiplier_facts, factor, multiplier_error = resolve_multipliers(
        pricing.get("multipliers"), at, usage.input_tokens, is_holiday
    )
    snapshot["multipliers"] = cast("JsonValue", multiplier_facts)
    if multiplier_error:
        reasons.add(multiplier_error)
    if price.stale:
        reasons.add("price_source_stale")
    unsupported = sorted(set(pricing) - {"text", "multipliers"})
    if unsupported:
        reasons.add("unsupported_price_unit")
        snapshot["unsupported_units"] = cast("JsonValue", unsupported)

    input_lane, input_error, input_rule = effective_lane(
        text_cost.get("input"), at, usage.input_tokens, is_holiday
    )
    output_lane, output_error, output_rule = effective_lane(
        text_cost.get("output"), at, usage.input_tokens, is_holiday
    )
    snapshot["effective_rates"] = {
        "input": input_lane or {},
        "output": output_lane or {},
        "input_override": input_rule,
        "output_override": output_rule,
    }
    reasons.update(error for error in (input_error, output_error) if error)
    charges = (
        _input_charge(input_lane, usage),
        _output_charge(output_lane, usage),
    )
    for charge in charges:
        reasons.update(charge.reasons)
    amount = sum((charge.amount for charge in charges), Decimal(0))
    known = any(charge.known for charge in charges)
    if multiplier_error:
        known = False
    else:
        amount *= factor
    if unsupported and not known:
        reasons.add("usage_incomplete")
    amount_value = _money(amount / _MILLION) if known else None
    status = _status(reasons, amount_value)
    return CostEstimate(
        status=status,
        amount=amount_value,
        currency=price.currency,
        reasons=tuple(sorted(reasons)),
        snapshot=snapshot,
    )


def _status(
    reasons: set[str], amount: str | None
) -> Literal["complete", "partial", "unknown"]:
    """Select a user-visible completeness state from known price facts."""
    if not reasons:
        return "complete"
    return "partial" if amount is not None else "unknown"


def _input_charge(lane: Mapping[str, object] | None, usage: Usage) -> _Charge:
    """Price normal, cached and cache-creation input token subsets."""
    if lane is None:
        if usage.input_tokens == 0:
            cached = usage.cached_input_tokens or 0
            created = usage.cache_creation_input_tokens or 0
            if cached + created:
                return _Charge(complete=False, reasons={"usage_inconsistent"})
            return _Charge(amount=Decimal(0), known=True)
        return _Charge(complete=False, reasons={"price_incomplete"})
    base = _rate(lane.get("price"))
    cache = _mapping(lane.get("cache")) or {}
    cached_rate = _rate(cache.get("read"))
    created_rate = _rate(cache.get("write"))
    cached_rate = base if cached_rate is None else cached_rate
    created_rate = base if created_rate is None else created_rate
    rates = _InputRates(base, cached_rate, created_rate)
    cached = usage.cached_input_tokens
    created = usage.cache_creation_input_tokens
    total = usage.input_tokens
    if total is None:
        return _known_cache_charge(cached, created, rates)
    return _total_input_charge(total, cached, created, rates)


def _total_input_charge(
    total: int,
    cached: int | None,
    created: int | None,
    rates: _InputRates,
) -> _Charge:
    """Price a known input total when all differently-priced subsets are known."""
    if total == 0:
        if (cached or 0) + (created or 0):
            return _Charge(complete=False, reasons={"usage_inconsistent"})
        return _Charge(amount=Decimal(0), known=True)
    missing_cached = cached is None and rates.cached != rates.regular
    missing_created = created is None and rates.created != rates.regular
    if missing_cached or missing_created:
        return _known_cache_charge(cached, created, rates)
    cached_count = cached or 0
    created_count = created or 0
    if cached_count + created_count > total:
        return _Charge(complete=False, reasons={"usage_inconsistent"})
    parts = (
        (total - cached_count - created_count, rates.regular),
        (cached_count, rates.cached),
        (created_count, rates.created),
    )
    return _charge_parts(parts)


def _known_cache_charge(
    cached: int | None,
    created: int | None,
    rates: _InputRates,
) -> _Charge:
    """Retain independently known cache charges when total input is missing."""
    parts = tuple(
        (count, rate)
        for count, rate in ((cached, rates.cached), (created, rates.created))
        if count is not None
    )
    charge = _charge_parts(parts)
    charge.complete = False
    charge.reasons.add("usage_incomplete")
    return charge


def _output_charge(lane: Mapping[str, object] | None, usage: Usage) -> _Charge:
    """Price output and separately reported reasoning token categories."""
    output = usage.output_tokens
    reasoning = usage.reasoning_tokens
    if output == 0:
        consistent = reasoning in (None, 0)
        return _Charge(
            amount=Decimal(0),
            known=consistent,
            complete=consistent,
            reasons=set() if consistent else {"usage_inconsistent"},
        )
    if lane is None:
        return _Charge(complete=False, reasons={"price_incomplete"})
    output_rate = _rate(lane.get("price"))
    reasoning_rate = _rate(lane.get("reasoning"))
    if reasoning_rate is None or reasoning_rate == output_rate:
        return _charge_parts(((output, output_rate),))
    if output is None or reasoning is None:
        return _Charge(complete=False, reasons={"usage_incomplete"})
    if reasoning > output:
        return _Charge(complete=False, reasons={"usage_inconsistent"})
    return _charge_parts(
        ((output - reasoning, output_rate), (reasoning, reasoning_rate))
    )


def _charge_parts(parts: tuple[tuple[int | None, Decimal | None], ...]) -> _Charge:
    """Sum priced token parts while preserving whether any subtotal is known."""
    charge = _Charge()
    for count, rate in parts:
        if count is None or (count and rate is None):
            charge.complete = False
            if count is None:
                charge.reasons.add("usage_incomplete")
            else:
                charge.reasons.add("price_incomplete")
        else:
            charge.known = True
            charge.amount += Decimal(count or 0) * (rate or Decimal(0))
    return charge


def _mapping(value: object) -> Mapping[str, object] | None:
    """Narrow untrusted price JSON to a string-keyed mapping."""
    if isinstance(value, Mapping) and all(isinstance(key, str) for key in value):
        return cast("Mapping[str, object]", value)
    return None


def _rate(value: object) -> Decimal | None:
    """Parse one non-negative source rate without binary float arithmetic."""
    mapping = _mapping(value)
    raw = mapping.get("price") if mapping is not None else value
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Decimal)):
        return None
    try:
        rate = Decimal(str(raw))
    except InvalidOperation:
        return None
    return rate if rate.is_finite() and rate >= 0 else None


def _canonical_json(value: object) -> bytes:
    """Serialize JSON price facts deterministically before they are accepted."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _money(value: Decimal) -> str:
    """Format an exact non-exponent decimal amount for durable storage."""
    return "0" if not value else format(value.normalize(), "f")
