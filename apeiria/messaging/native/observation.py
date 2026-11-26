"""Capture finite JSON observations without retaining native objects or binaries."""

import json
from datetime import datetime
from enum import Enum
from typing import Any, Literal, override
from uuid import UUID

from nonebot.utils import DataclassEncoder
from pydantic import BaseModel, JsonValue, TypeAdapter

from apeiria.messaging.types import MAX_OBSERVATION_SIZE, Observation

__all__ = ["snapshot"]

_JSON = TypeAdapter(dict[str, JsonValue])
_SECRETS = frozenset(
    {
        "authorization",
        "access_token",
        "token",
        "password",
        "secret",
        "api_key",
        "cookie",
    }
)


class Encoder(DataclassEncoder):
    """Serialize known native value types without retaining SDK objects."""

    @override
    def default(self, o: Any) -> Any:
        """Encode typed values without stringifying arbitrary objects."""
        if isinstance(o, Enum):
            return o.value
        if isinstance(o, UUID):
            return str(o)
        if isinstance(o, BaseModel):
            return o.model_dump(mode="python", exclude_unset=True)
        if isinstance(o, datetime):
            return o.isoformat()
        return super().default(o)


def snapshot(kind: Literal["event", "api"], payload: dict[str, Any]) -> Observation:
    """Detach a bounded snapshot, masking credential fields and reporting omission."""
    try:
        chunks = []
        size = 0
        encoder = Encoder(ensure_ascii=False, allow_nan=False)
        for chunk in encoder.iterencode(payload):
            size += len(chunk.encode("utf-8"))
            if size > MAX_OBSERVATION_SIZE:
                return Observation(kind=kind, omitted="size")
            chunks.append(chunk)
        value = _JSON.validate_json("".join(chunks))
        redacted = _redact(value)
        if (
            len(json.dumps(redacted, ensure_ascii=False).encode("utf-8"))
            > MAX_OBSERVATION_SIZE
        ):
            return Observation(kind=kind, omitted="size")
        return Observation(kind=kind, payload=redacted)
    except TypeError, ValueError, OverflowError, RecursionError, UnicodeError:
        return Observation(kind=kind, omitted="encoding")


def _redact(value: Any) -> Any:
    """Replace named credential values without changing ordinary message text."""
    if isinstance(value, dict):
        return {
            key: "[redacted]" if key.casefold() in _SECRETS else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value
