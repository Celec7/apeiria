"""Capture bounded operational logs with retained cursor-based reads."""

import asyncio
import json
import logging
import math
import os
import re
import threading
from collections import deque
from collections.abc import AsyncGenerator
from contextlib import AbstractContextManager, suppress
from io import TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, override
from uuid import uuid4

from nonebot.log import default_filter, logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from apeiria.files import locked

__all__ = ["AccessLog", "Entry", "LogError", "LogFilter", "Logs", "Page"]

if TYPE_CHECKING:
    from loguru import Message

MAX_FILE = 5 * 1024 * 1024
MAX_FILES = 6
MAX_SCAN = 1024 * 1024
MAX_LINE = 65536
MAX_TEXT = 8192
MAX_RESULTS = 200
SEGMENT = re.compile(r"^([0-9]{20})-([0-9a-f]{32})$")
CURSOR = re.compile(r"^([0-9]{20}-[0-9a-f]{32}):([0-9]{1,12})$")


class LogError(ValueError):
    """Reject a malformed log cursor, filter or unavailable retained file."""


class LogFilter(BaseModel):
    """Bind one bounded level, text, source and half-open time filter."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    level: int = Field(default=0, ge=0, le=100)
    query: str = Field(default="", max_length=256)
    source: str = Field(default="", max_length=256)
    start: float | None = None
    end: float | None = None

    @model_validator(mode="after")
    def valid_range(self) -> LogFilter:
        """Reject non-finite and inverted Unix timestamp boundaries."""
        if (
            (self.start is not None and not math.isfinite(self.start))
            or (self.end is not None and not math.isfinite(self.end))
            or (
                self.start is not None
                and self.end is not None
                and self.start >= self.end
            )
        ):
            raise ValueError("日志时间范围无效")
        return self


DEFAULT_FILTER = LogFilter()


class Entry(BaseModel):
    """Expose a bounded log message and its opaque ending cursor."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    cursor: str
    timestamp: float
    level: str
    number: int
    source: str
    text: str
    truncated: bool = False


class Page(BaseModel):
    """Describe scanned history or forward progress, including visible gaps."""

    model_config = ConfigDict(frozen=True)
    entries: tuple[Entry, ...]
    cursor: str | None
    tail: str | None
    more: bool
    gap: bool = False
    failed_writes: int = 0
    error: str | None = None


def _parse(cursor: str) -> tuple[str, int]:
    """Decode a bounded opaque position without accepting arbitrary file paths."""
    match = CURSOR.fullmatch(cursor)
    if match is None:
        raise LogError("日志游标无效，请重新读取历史")
    return match[1], int(match[2])


def _check(limit: int) -> None:
    """Keep every caller's filter and page work within the same finite bounds."""
    if not 1 <= limit <= MAX_RESULTS:
        raise LogError("日志分页大小无效")


def _complete_end(handle: BinaryIO, end: int) -> int:
    """Clamp a readable end backward to the last complete record newline."""
    position = end
    while position > 0:
        start = max(0, position - MAX_LINE)
        handle.seek(start)
        block = handle.read(position - start)
        index = block.rfind(b"\n")
        if index >= 0:
            return start + index + 1
        position = start
    return 0


def _matches(entry: Entry, filters: LogFilter) -> bool:
    """Apply severity, text, source and half-open timestamp filters."""
    return (
        entry.number >= filters.level
        and (
            not filters.query
            or filters.query.casefold() in (entry.source + "\n" + entry.text).casefold()
        )
        and (not filters.source or filters.source.casefold() in entry.source.casefold())
        and (filters.start is None or entry.timestamp >= filters.start)
        and (filters.end is None or entry.timestamp < filters.end)
    )


class _AccessFile(RotatingFileHandler):
    """Rotate private access files without printing a rejected raw log record."""

    failures = 0

    @override
    def _open(self) -> TextIOWrapper:
        """Create every retained generation with private file permissions."""
        return open(
            self.baseFilename,
            "a",
            encoding="utf-8",
            opener=lambda path, flags: os.open(path, flags, 0o600),
        )

    @override
    def handleError(self, record: logging.LogRecord) -> None:
        """Count write failures for reporting outside the file handler lock."""
        self.failures += 1


class AccessLog(logging.Filter):
    """Retain sanitized HTTP accesses and forward only failures to native sinks."""

    def __init__(self, root: Path) -> None:
        """Locate the independent file without changing global logging yet."""
        super().__init__()
        self.path = root / "data/logs/access.log"
        self._mutex = threading.RLock()
        self._file: _AccessFile | None = None
        self._guard: AbstractContextManager[int] | None = None
        self._installed = False
        self._reported = False

    def start(self) -> None:
        """Attach after native logging configuration and own one rotating writer."""
        if self._installed:
            return
        self._installed = True
        logging.getLogger("uvicorn.access").addFilter(self)
        try:
            guard = locked(self.path.with_name("access-writer"), blocking=False)
            guard.__enter__()
            self._guard = guard
            self._file = _AccessFile(
                self.path,
                maxBytes=MAX_FILE,
                backupCount=MAX_FILES - 1,
                encoding="utf-8",
            )
            self._file.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        except OSError:
            logger.exception(
                "Access log capture unavailable; HTTP errors remain visible"
            )
            # Keep sanitization installed even when the dedicated file is unavailable.
            self._release()

    def _release(self) -> None:
        """Close the file before relinquishing the cooperative writer lock."""
        with self._mutex:
            if self._file is not None:
                self._file.close()
                self._file = None
            if self._guard is not None:
                self._guard.__exit__(None, None, None)
                self._guard = None

    def close(self) -> None:
        """Remove only this filter and serialize closure with active file writes."""
        logging.getLogger("uvicorn.access").removeFilter(self)
        self._installed = False
        self._release()

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        """Drop sensitive fields before either file capture or native forwarding."""
        status = None
        match record.args:
            case (str(client), str(method), str(path), str(version), int(code)):
                status = code
                fields = [
                    json.dumps(value[:1024], ensure_ascii=True)[1:-1]
                    for value in (client, method, path.split("?", 1)[0], version)
                ]
                record.msg = '{} - "{} {} HTTP/{}" {}'.format(*fields, code)
            case _:
                record.msg = "Unrecognized Uvicorn access record"
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        if status is None or status >= 400:  # noqa: PLR2004
            record.levelno = max(record.levelno, logging.WARNING)
            record.levelname = logging.getLevelName(record.levelno)
        report = False
        with self._mutex:
            if self._file is not None:
                self._file.handle(record)
                if self._file.failures and not self._reported:
                    self._reported = True
                    report = True
        if report:
            logger.error(
                "Access log writes failed; "
                "retained HTTP access history may be incomplete"
            )
        return status is None or status >= 400 or record.levelno >= logging.WARNING  # noqa: PLR2004


class Logs:
    """Own one process sink, bounded rotation and cursor-based retained reads."""

    def __init__(self, root: Path) -> None:
        """Locate operational files without acquiring a handler during assembly."""
        self.root = root / "data/logs"
        self._mutex = threading.RLock()
        self._handler: int | None = None
        self._guard: AbstractContextManager[int] | None = None
        self._file = None
        self._segment = ""
        self._size = 0
        self.failed_writes = 0
        self.error: str | None = None

    def start(self) -> None:
        """Capture native-startup onward while leaving existing NoneBot sinks intact."""
        if self._handler is not None:
            return
        guard = locked(self.root / "writer", blocking=False)
        try:
            guard.__enter__()
            self._guard = guard
            self._rotate()
            self._handler = logger.add(
                self._capture,
                level=0,
                filter=default_filter,
                format="{message}",
                colorize=False,
                backtrace=False,
                diagnose=False,
                enqueue=False,
                catch=True,
            )
            self.error = None
        except OSError:
            self.error = "日志文件无法写入或已有其他写入进程，请检查日志目录和终端输出"
            self.close()
            logger.exception(
                "Operational log capture unavailable; console sinks remain active"
            )

    def close(self) -> None:
        """Detach only the owned handler before closing its file and process claim."""
        handler, self._handler = self._handler, None
        # Handler removal waits for its sink, so it must run outside the sink mutex.
        if handler is not None:
            with suppress(ValueError):
                logger.remove(handler)
        with self._mutex:
            if self._file is not None:
                self._file.close()
                self._file = None
            if self._guard is not None:
                self._guard.__exit__(None, None, None)
                self._guard = None

    def _catalog(self) -> list[Path]:
        """List only owner-shaped segment names in retained write order."""
        if not self.root.exists():
            return []
        return sorted(
            path
            for path in self.root.glob("*.jsonl")
            if SEGMENT.fullmatch(path.stem) and path.is_file() and not path.is_symlink()
        )

    def _rotate(self) -> None:
        """Open a fresh immutable identity before removing old retained segments."""
        if self._file is not None:
            self._file.close()
            self._file = None
        files = self._catalog()
        serial = int(files[-1].stem.split("-", 1)[0]) + 1 if files else 1
        self._segment = f"{serial:020d}-{uuid4().hex}"
        descriptor = os.open(
            self.root / f"{self._segment}.jsonl",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND,
            0o600,
        )
        self._file = os.fdopen(descriptor, "ab")
        self._size = 0
        for path in files[: max(0, len(files) + 1 - MAX_FILES)]:
            path.unlink(missing_ok=True)

    def _capture(self, message: Message) -> None:
        """Write one bounded record synchronously without recursive logger calls."""
        record = message.record
        rendered = str(message)
        text = rendered[:MAX_TEXT].encode("utf-8", "replace").decode()
        raw = {
            "timestamp": record["time"].timestamp(),
            "level": record["level"].name[:64].encode("utf-8", "replace").decode(),
            "number": record["level"].no,
            "source": (record["name"] or "")[:256].encode("utf-8", "replace").decode(),
            "text": text,
            "truncated": text != rendered,
        }
        content = json.dumps(raw, ensure_ascii=False).encode() + b"\n"
        with self._mutex:
            try:
                if self._file is None:
                    reason = "Log sink is closed"
                    raise OSError(reason)  # noqa: TRY301
                if self._size and self._size + len(content) > MAX_FILE:
                    self._rotate()
                self._file.write(content)
                self._file.flush()
                self._size += len(content)
            except OSError:
                self.failed_writes += 1
                self.error = "日志写入失败，部分输出可能未保留；请检查终端与日志目录"
                raise

    def _page(
        self,
        entries: list[Entry],
        cursor: str | None,
        tail: str | None,
        *,
        more: bool,
        gap: bool,
    ) -> Page:
        """Attach persistent capture degradation to an otherwise readable page."""
        return Page(
            entries=tuple(entries),
            cursor=cursor,
            tail=tail,
            more=more,
            gap=gap,
            failed_writes=self.failed_writes,
            error=self.error,
        )

    def _lines(self, path: Path, start: int, end: int) -> tuple[list[Entry], int, bool]:
        """Parse bounded records and expose corrupt or partial content as a gap."""
        entries = []
        gap = False
        position = start
        with path.open("rb") as handle:
            handle.seek(start)
            while handle.tell() < end:
                raw = handle.readline(MAX_LINE)
                if not raw or not raw.endswith(b"\n"):
                    gap = True
                    break
                position = handle.tell()
                try:
                    entry = Entry.model_validate(
                        {**json.loads(raw), "cursor": f"{path.stem}:{handle.tell()}"}
                    )
                    entries.append(entry)
                except ValueError, TypeError, ValidationError:
                    gap = True
        return entries, position, gap

    def history(  # noqa: C901, PLR0915 - bounded traversal across retained segments.
        self,
        *,
        before: str | None = None,
        limit: int = 100,
        filters: LogFilter = DEFAULT_FILTER,
    ) -> Page:
        """Read a bounded backward window and return its forward tail for SSE."""
        criteria = filters
        _check(limit)
        position = _parse(before) if before is not None else None
        with self._mutex:
            files = self._catalog()
            if not files:
                return self._page([], None, None, more=False, gap=before is not None)
            gap = position is not None and not any(
                path.stem == position[0] for path in files
            )
            if position is not None and not gap:
                files = [path for path in files if path.stem <= position[0]]
            remaining = MAX_SCAN
            entries: deque[Entry] = deque()
            cursor = None
            tail = None
            more = False
            for path in reversed(files):
                size = path.stat().st_size
                end = (
                    position[1]
                    if position and path.stem == position[0] and not gap
                    else size
                )
                if end > size:
                    gap = True
                    end = size
                explicit = (
                    position is not None
                    and path.stem == position[0]
                    and end == position[1]
                )
                with path.open("rb") as handle:
                    if end:
                        handle.seek(end - 1)
                        if handle.read(1) != b"\n":
                            if explicit:
                                raise LogError("日志游标不在完整记录边界，请重新读取")
                            end = _complete_end(handle, end)
                            gap = True
                    start = max(0, end - remaining)
                    if start:
                        handle.seek(start - 1)
                        if handle.read(1) != b"\n":
                            handle.readline(MAX_LINE)
                        start = handle.tell()
                if tail is None:
                    tail = f"{path.stem}:{end}"
                values, _, invalid = self._lines(path, start, end)
                gap = gap or invalid
                matching = [entry for entry in values if _matches(entry, criteria)]
                entries.extendleft(reversed(matching))
                cursor = f"{path.stem}:{start}"
                remaining -= end - start
                more = start > 0 or path != files[0]
                if len(entries) >= limit:
                    selected = list(entries)[-limit:]
                    # Resume immediately before the first selected line.
                    index = (
                        next(
                            i
                            for i, entry in enumerate(values)
                            if entry.cursor == selected[0].cursor
                        )
                        if selected[0] in values
                        else 0
                    )
                    offset = (
                        start if index == 0 else _parse(values[index - 1].cursor)[1]
                    )
                    cursor = f"{path.stem}:{offset}"
                    more = offset > 0 or path != files[0]
                    return self._page(selected, cursor, tail, more=more, gap=gap)
                if remaining <= 0:
                    break
            return self._page(list(entries), cursor, tail, more=more, gap=gap)

    def read(
        self,
        after: str,
        *,
        limit: int = 100,
        filters: LogFilter = DEFAULT_FILTER,
    ) -> Page:
        """Scan forward with a finite budget, advancing through filtered-out records."""
        criteria = filters
        _check(limit)
        segment, offset = _parse(after)
        with self._mutex:
            files = self._catalog()
            gap = not any(path.stem == segment for path in files)
            if gap and files:
                segment, offset = files[0].stem, 0
            files = [path for path in files if path.stem >= segment]
            entries = []
            cursor = after
            budget = MAX_SCAN
            for path in files:
                size = path.stat().st_size
                start = offset if path.stem == segment else 0
                if start > size:
                    start = 0
                    gap = True
                with path.open("rb") as handle:
                    if start:
                        handle.seek(start - 1)
                        if handle.read(1) != b"\n":
                            raise LogError("日志游标不在完整记录边界，请重新读取")
                values, scanned, invalid = self._lines(
                    path, start, min(size, start + budget)
                )
                gap = gap or invalid
                for entry in values:
                    cursor = entry.cursor
                    if _matches(entry, criteria):
                        entries.append(entry)
                    if len(entries) >= limit:
                        return self._page(entries, cursor, cursor, more=True, gap=gap)
                cursor = f"{path.stem}:{scanned}"
                budget -= scanned - start
                if budget <= 0:
                    return self._page(entries, cursor, cursor, more=True, gap=gap)
            return self._page(entries, cursor, cursor, more=False, gap=gap)

    async def follow(
        self,
        after: str,
        *,
        filters: LogFilter = DEFAULT_FILTER,
    ) -> AsyncGenerator[Page]:
        """Follow retained pages without producer tasks or client queues."""
        criteria = filters
        previous = None
        while True:
            page = await asyncio.to_thread(
                self.read,
                after,
                filters=criteria,
            )
            if (
                page.entries
                or page.cursor != after
                or (page.gap, page.failed_writes, page.error) != previous
            ):
                yield page
                previous = (page.gap, page.failed_writes, page.error)
            after = page.cursor or after
            if not page.more:
                await asyncio.sleep(0.25)
