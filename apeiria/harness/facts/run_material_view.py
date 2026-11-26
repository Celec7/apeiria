"""Render retained execution material as bounded, safe UTF-8 slices."""

import json
import re
from typing import Literal

from pydantic import Field

from apeiria.harness.facts.materials import RunMaterialAccess
from apeiria.harness.types import HarnessError, Value

MAX_RUN_MATERIAL_CHUNK = 64 * 1024
MAX_RUN_MATERIAL_RENDER_BYTES = 16 * 1024 * 1024
MIN_RUN_MATERIAL_CHUNK = 4
MAX_TOOL_CALL_ID_LENGTH = 128
UTF8_CONTINUATION_MASK = 0b1100_0000
UTF8_CONTINUATION_PREFIX = 0b1000_0000


class RunMaterialChunk(Value):
    """Return one bounded safe-text slice with evidence about material availability."""

    state: Literal["available", "expired", "missing", "not_recorded"]
    format: str | None = None
    text: str | None = None
    offset: int = Field(ge=0)
    total: int | None = Field(default=None, ge=0)
    next_offset: int | None = Field(default=None, ge=0)
    expires_at_ms: int | None = Field(default=None, ge=0)


def validate_material_page(run_id: str, step_id: str, offset: int, length: int) -> None:
    """Reject unbounded or malformed material requests before reading content."""
    if (
        re.fullmatch(r"[0-9a-f]{32}", run_id) is None
        or re.fullmatch(r"[0-9a-f]{32}", step_id) is None
    ):
        raise HarnessError("执行步骤标识无效")
    if offset < 0 or not MIN_RUN_MATERIAL_CHUNK <= length <= MAX_RUN_MATERIAL_CHUNK:
        raise HarnessError("执行材料读取范围无效")


def not_recorded(offset: int) -> RunMaterialChunk:
    """Represent a step that has no persisted material reference for this part."""
    return RunMaterialChunk(state="not_recorded", offset=offset)


def compact_json_bytes(value: object) -> int:
    """Bound reconstructed model input before retaining multiple child materials."""
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise HarnessError("执行材料无法安全呈现") from exc
    return len(encoded)


def unavailable(access: RunMaterialAccess, offset: int) -> RunMaterialChunk:
    """Keep missing content distinct from a run hold with recorded expiry evidence."""
    return RunMaterialChunk(
        state=access.state,
        offset=offset,
        expires_at_ms=access.expires_at_ms,
    )


def chunk_json(
    format_: str,
    value: object,
    *,
    offset: int,
    length: int,
    expires_at_ms: int | None,
) -> RunMaterialChunk:
    """Render persisted JSON as a bounded UTF-8 byte slice for the manager UI."""
    try:
        encoder = json.JSONEncoder(ensure_ascii=False, indent=2, allow_nan=False)
        pieces: list[str] = []
        total = 0
        for piece in encoder.iterencode(value):
            total += len(piece.encode("utf-8"))
            if total > MAX_RUN_MATERIAL_RENDER_BYTES:
                break
            pieces.append(piece)
    except (TypeError, ValueError) as exc:
        raise HarnessError("执行材料无法安全呈现") from exc
    if total > MAX_RUN_MATERIAL_RENDER_BYTES:
        raise HarnessError("执行材料超过单次呈现上限")
    encoded = "".join(pieces).encode("utf-8")
    start = min(offset, len(encoded))
    while (
        start < len(encoded)
        and encoded[start] & UTF8_CONTINUATION_MASK == UTF8_CONTINUATION_PREFIX
    ):
        start += 1
    end = min(len(encoded), start + length)
    while (
        end > start
        and end < len(encoded)
        and encoded[end] & UTF8_CONTINUATION_MASK == UTF8_CONTINUATION_PREFIX
    ):
        end -= 1
    return RunMaterialChunk(
        state="available",
        format=format_,
        text=encoded[start:end].decode("utf-8"),
        offset=start,
        total=len(encoded),
        next_offset=end if end < len(encoded) else None,
        expires_at_ms=expires_at_ms,
    )
