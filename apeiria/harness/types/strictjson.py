"""Parse model JSON output without permissive duplicate or constant handling."""

import json
from typing import Any


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate keys that permissive parsers would silently replace."""
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            reason = "JSON 包含重复键"
            raise ValueError(reason)
        value[key] = item
    return value


def _reject_constant(_value: str) -> None:
    """Reject nonstandard NaN and Infinity values from a nonconforming endpoint."""
    raise ValueError


def strict_json(text: str) -> Any:
    """Decode JSON text while rejecting duplicate keys and non-finite constants."""
    return json.loads(
        text, object_pairs_hook=_unique_object, parse_constant=_reject_constant
    )
