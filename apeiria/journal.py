"""Retain command progress in bounded, cursor-addressable operation log records."""

import json
import os
import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nonebot.log import logger
from pydantic import BaseModel, ConfigDict

MAX_BYTES = 8 * 1024 * 1024
"""Bound one operation log so retained progress cannot exhaust memory or disk."""

TRUNCATION_MESSAGE = "日志已达到单个操作的大小上限，后续输出已截断"
"""Explain why a bounded operation log stops at its final retained record."""

_MARKER_BUDGET = 512
"""Reserve enough bytes for one state marker inside the per-operation limit."""


@dataclass(slots=True)
class _Operation:
    """Carry the owned log path and its one-way truncation state."""

    path: Path
    truncated: bool = False


_current: ContextVar[_Operation | None] = ContextVar("operation_log", default=None)


class JournalError(ValueError):
    """Reject invalid cursors or unavailable retained progress records."""


class Entry(BaseModel):
    """Describe a retained log fragment and its ending byte-offset cursor."""

    model_config = ConfigDict(frozen=True)
    id: int
    created_at: float
    stream: Literal["stdout", "stderr", "state"]
    text: str


@contextmanager
def record(directory: Path) -> Generator[None]:
    """Scope output capture to one owned operation task and reset it on exit."""
    path = directory / "log.jsonl"
    _repair_tail(path)
    token = _current.set(_Operation(path))
    try:
        yield
    finally:
        _current.reset(token)


def _repair_tail(path: Path) -> None:
    """Drop an interrupted final line so the next append starts a valid record."""
    try:
        with path.open("r+b") as handle:
            handle.seek(0, os.SEEK_END)
            end = handle.tell()
            if end == 0:
                return
            handle.seek(end - 1)
            if handle.read(1) == b"\n":
                return
            position = end
            while position:
                start = max(0, position - 8192)
                handle.seek(start)
                block = handle.read(position - start)
                index = block.rfind(b"\n")
                if index >= 0:
                    handle.truncate(start + index + 1)
                    return
                position = start
            handle.truncate(0)
    except OSError:
        return


def output(stream: str, text: str) -> None:
    """Append actual progress without making log availability an operation outcome."""
    operation = _current.get()
    if operation is None or operation.truncated:
        return
    budget = max(0, MAX_BYTES - _MARKER_BUDGET)
    size = _file_size(operation.path)
    for offset in range(0, len(text), 8192):
        content = _record(stream, text[offset : offset + 8192])
        if size + len(content) > budget:
            if _append(operation.path, _record("state", TRUNCATION_MESSAGE)):
                operation.truncated = True
            return
        if not _append(operation.path, content):
            return
        size += len(content)


def _record(stream: str, text: str) -> bytes:
    """Encode one complete progress or state record as a newline-terminated line."""
    return (
        json.dumps(
            {"created_at": time.time(), "stream": stream, "text": text},
            ensure_ascii=False,
        ).encode()
        + b"\n"
    )


def _file_size(path: Path) -> int:
    """Read the current appended size so concurrent records cannot bypass the cap."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _append(path: Path, content: bytes) -> bool:
    """Durably append one complete record, reporting availability without raising."""
    try:
        with path.open("ab") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        logger.exception("Operation progress could not be retained")
        return False
    return True


def read(directory: Path, *, after: int = 0, limit: int = 100) -> tuple[Entry, ...]:
    """Read complete retained records without buffering an entire command log."""
    if after < 0 or not 1 <= limit <= 100:  # noqa: PLR2004
        reason = "操作日志游标或分页大小无效"
        raise JournalError(reason)
    path = directory / "log.jsonl"
    if not path.exists() and after == 0:
        return ()
    result = []
    try:
        with path.open("rb") as handle:
            if after:
                handle.seek(after - 1)
                if handle.read(1) != b"\n":
                    raise ValueError  # noqa: TRY301
            handle.seek(after)
            for _ in range(limit):
                line = handle.readline(131072)
                if not line or not line.endswith(b"\n"):
                    break
                result.append(
                    Entry.model_validate({**json.loads(line), "id": handle.tell()})
                )
    except (ValueError, OSError) as exc:
        reason = "操作日志游标无效或记录不可用，请重新读取"
        raise JournalError(reason) from exc
    return tuple(result)
