"""Evaluate the conditional rules published with model price data."""

from collections.abc import Callable, Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import cast

from pydantic import JsonValue

HolidayLookup = Callable[[str, date], bool | None]
_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_CLOCK_PARTS = 2
_HOURS_PER_DAY = 24
_MINUTES_PER_HOUR = 60


def resolve_multipliers(
    value: object,
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> tuple[list[dict[str, JsonValue]], Decimal, str | None]:
    """Resolve global price factors, preserving indeterminate conditions."""
    if value is None:
        return [], Decimal(1), None
    if not isinstance(value, list):
        return [], Decimal(1), "invalid_price_rule"
    result: list[dict[str, JsonValue]] = []
    factor_total = Decimal(1)
    for index, raw in enumerate(value):
        rule = _mapping(raw)
        factor = _decimal(rule.get("factor")) if rule else None
        condition = _condition(
            rule.get("when") if rule else None,
            at,
            context_tokens,
            is_holiday,
        )
        if factor is None:
            return result, factor_total, "invalid_price_rule"
        if condition is None and factor != 1:
            result.append({"index": index, "state": "unknown"})
            return result, factor_total, "price_condition_unknown"
        state = "applied" if condition else "skipped"
        result.append({"index": index, "factor": str(factor), "state": state})
        if condition:
            factor_total *= factor
    return result, factor_total, None


def effective_lane(
    value: object,
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> tuple[dict[str, JsonValue] | None, str | None, int | None]:
    """Apply an unambiguous conditional price override to one text lane."""
    base = _mapping(value)
    if base is None:
        return None, "price_incomplete", None
    overrides = base.get("overrides")
    if overrides is None:
        return cast("dict[str, JsonValue]", dict(base)), None, None
    if not isinstance(overrides, list):
        return None, "invalid_price_rule", None
    return _apply_overrides(base, overrides, at, context_tokens, is_holiday)


def _apply_overrides(
    base: Mapping[str, object],
    overrides: list[object],
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> tuple[dict[str, JsonValue] | None, str | None, int | None]:
    """Return the base or one uniquely selected price override."""
    matches, unknown = _matching_overrides(overrides, at, context_tokens, is_holiday)
    if unknown:
        return None, "price_condition_unknown", None
    if len(matches) > 1:
        return None, "overlapping_price_rules", None
    if not matches:
        return cast("dict[str, JsonValue]", dict(base)), None, None
    index, override = matches[0]
    return (
        cast(
            "dict[str, JsonValue]",
            {
                **base,
                **{key: item for key, item in override.items() if key != "when"},
            },
        ),
        None,
        index,
    )


def _matching_overrides(
    values: list[object],
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> tuple[list[tuple[int, Mapping[str, object]]], bool]:
    """Collect matching overrides and whether any rule cannot be decided."""
    matches: list[tuple[int, Mapping[str, object]]] = []
    unknown = False
    for index, raw in enumerate(values):
        override = _mapping(raw)
        if override is None:
            return [], True
        condition = _condition(override.get("when"), at, context_tokens, is_holiday)
        if condition is True:
            matches.append((index, override))
        elif condition is None:
            unknown = True
    return matches, unknown


def _condition(
    value: object,
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> bool | None:
    """Evaluate a conjunction of supported models.dev rule clauses."""
    mapping = _mapping(value)
    if mapping is None:
        return None
    outcomes = [
        _clause(key, operand, at, context_tokens, is_holiday)
        for key, operand in mapping.items()
    ]
    return _all(outcomes)


def _clause(
    key: str,
    operand: object,
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> bool | None:
    """Evaluate one temporal, context, holiday or logical rule clause."""
    if key in {"all", "any"}:
        return _logical(key, operand, at, context_tokens, is_holiday)
    if key == "not":
        result = _condition(operand, at, context_tokens, is_holiday)
        return None if result is None else not result
    return _data_clause(key, operand, at, context_tokens, is_holiday)


def _logical(
    key: str,
    operand: object,
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> bool | None:
    """Combine nested ``all`` or ``any`` source conditions."""
    if not isinstance(operand, list):
        return None
    children = [_condition(item, at, context_tokens, is_holiday) for item in operand]
    return _all(children) if key == "all" else _any(children)


def _data_clause(
    key: str,
    operand: object,
    at: datetime,
    context_tokens: int | None,
    is_holiday: HolidayLookup | None,
) -> bool | None:
    """Resolve one supported primitive source condition."""
    if key == "utc_days":
        values = _mapping(operand)
        days = values.get("in") if values else None
        if isinstance(days, list) and all(isinstance(item, str) for item in days):
            return _DAY_NAMES[at.weekday()] in days
        return None
    if key == "utc_hours":
        return _hour_clause(operand, at)
    if key == "context":
        return _context_clause(operand, context_tokens)
    if key == "holiday":
        values = _mapping(operand)
        country = values.get("equals") if values else None
        if isinstance(country, str) and is_holiday is not None:
            return is_holiday(country, at.date())
    return None


def _hour_clause(value: object, at: datetime) -> bool | None:
    """Compare UTC time with supported ``HH:MM`` boundaries."""
    rule = _mapping(value)
    if rule is None:
        return None
    current = (at.hour, at.minute, at.second, at.microsecond)
    outcomes: list[bool | None] = []
    for operator, boundary in rule.items():
        limit = _hour(boundary)
        if operator not in {"gte", "gt", "lt", "lte"} or limit is None:
            outcomes.append(None)
        else:
            outcomes.append(
                {
                    "gte": current >= limit,
                    "gt": current > limit,
                    "lt": current < limit,
                    "lte": current <= limit,
                }[operator]
            )
    return _all(outcomes)


def _hour(value: object) -> tuple[int, int, int, int] | None:
    """Parse a two-part UTC hour boundary without accepting invalid ranges."""
    if not isinstance(value, str):
        return None
    parts = value.split(":")
    if len(parts) != _CLOCK_PARTS or not all(part.isdigit() for part in parts):
        return None
    hour, minute = map(int, parts)
    if hour >= _HOURS_PER_DAY or minute >= _MINUTES_PER_HOUR:
        return None
    return hour, minute, 0, 0


def _context_clause(value: object, context_tokens: int | None) -> bool | None:
    """Compare request input tokens with a source context-size override."""
    rule = _mapping(value)
    if rule is None or context_tokens is None:
        return None
    outcomes: list[bool | None] = []
    current = Decimal(context_tokens)
    for operator, raw_limit in rule.items():
        limit = _decimal(raw_limit)
        if operator not in {"gt", "gte", "lt", "lte", "equals"} or limit is None:
            outcomes.append(None)
        else:
            outcomes.append(
                {
                    "gt": current > limit,
                    "gte": current >= limit,
                    "lt": current < limit,
                    "lte": current <= limit,
                    "equals": current == limit,
                }[operator]
            )
    return _all(outcomes)


def _mapping(value: object) -> Mapping[str, object] | None:
    """Narrow untrusted rule JSON to a string-keyed mapping."""
    if isinstance(value, Mapping) and all(isinstance(key, str) for key in value):
        return value
    return None


def _decimal(value: object) -> Decimal | None:
    """Parse one finite non-negative numeric rule operand."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation, TypeError, ValueError:
        return None
    return result if result.is_finite() and result >= 0 else None


def _all(values: list[bool | None]) -> bool | None:
    """Combine tri-state predicates using conservative conjunction."""
    if False in values:
        return False
    return None if None in values else True


def _any(values: list[bool | None]) -> bool | None:
    """Combine tri-state predicates using conservative disjunction."""
    if True in values:
        return True
    return None if None in values else False
