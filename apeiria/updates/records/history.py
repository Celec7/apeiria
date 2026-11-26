"""Persist one update record and its bounded progress log."""

import time
from pathlib import Path

from apeiria import journal
from apeiria.files import write

from .model import UpdateRecord

ROOT = "data/updates"
CURRENT = "current"
IDENTITY_LENGTH = 32


def _identity(value: str) -> str:
    """Require the fixed lowercase update identity shape."""
    if len(value) != IDENTITY_LENGTH or any(
        character not in "0123456789abcdef" for character in value
    ):
        raise ValueError("更新记录标识无效")
    return value


def directory(root: Path, identity: str) -> Path:
    """Return the private directory for one validated update identity."""
    return root / ROOT / _identity(identity)


def path(root: Path, identity: str) -> Path:
    """Return the record path without creating any directory."""
    return directory(root, identity) / "record.json"


def read(root: Path, identity: str) -> UpdateRecord:
    """Read one complete record and reject records written for another identity."""
    try:
        record = UpdateRecord.model_validate_json(path(root, identity).read_bytes())
    except FileNotFoundError as exc:
        raise ValueError("更新记录不存在") from exc
    if record.id != identity:
        raise ValueError("更新记录身份不匹配")
    return record


def save(root: Path, record: UpdateRecord) -> UpdateRecord:
    """Publish a complete record before reporting its phase to readers."""
    value = record.model_copy(update={"updated_at": time.time()})
    write(path(root, value.id), value.model_dump_json().encode(), replace=True)
    return value


def update(root: Path, record: UpdateRecord, **changes: object) -> UpdateRecord:
    """Replace selected fields while retaining the same operation identity."""
    return save(root, record.model_copy(update=changes))


def append(root: Path, identity: str, text: str, *, stream: str = "state") -> None:
    """Append one bounded advisory progress record; log failure is not an outcome."""
    target = directory(root, identity)
    target.mkdir(parents=True, exist_ok=True)
    with journal.record(target):
        journal.output(stream, text)


def entries(root: Path, identity: str, *, after: int = 0) -> tuple[journal.Entry, ...]:
    """Read retained progress without exposing an unbounded log."""
    return journal.read(directory(root, identity), after=after)


def set_current(root: Path, identity: str) -> None:
    """Mark the single update that the next process must verify."""
    write(root / ROOT / CURRENT, _identity(identity).encode(), replace=True)


def current(root: Path) -> str | None:
    """Read the pending update identity, if any."""
    try:
        return _identity((root / ROOT / CURRENT).read_text().strip())
    except FileNotFoundError, ValueError:
        return None


def clear_current(root: Path) -> None:
    """Remove the pending marker after a committed or rolled-back update."""
    (root / ROOT / CURRENT).unlink(missing_ok=True)


def latest(root: Path) -> UpdateRecord | None:
    """Read the newest retained record for status and recovery entry points."""
    parent = root / ROOT
    if not parent.is_dir():
        return None
    records = []
    for entry in parent.glob("*/record.json"):
        try:
            records.append(UpdateRecord.model_validate_json(entry.read_bytes()))
        except ValueError, OSError:
            continue
    return max(records, key=lambda item: item.created_at, default=None)
