"""Inspect, back up and reclaim SQLite storage without changing business facts."""

import os
import sqlite3
import tempfile
import time
from collections.abc import Generator
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

from alembic.util.exc import CommandError
from pydantic import BaseModel, ConfigDict, computed_field

from apeiria.db.locking import DatabaseError, lease
from apeiria.files import locked

MAX_ISSUES = 100
CHECK_SECONDS = 30
WRITE_SECONDS = 120


class Storage(BaseModel):
    """Describe logical pages and observed main-file and WAL sizes."""

    model_config = ConfigDict(frozen=True)
    revision: str
    journal_mode: str
    page_count: int
    free_pages: int
    page_size: int
    database_bytes: int
    wal_bytes: int


class Violation(BaseModel):
    """Identify a foreign-key violation without returning stored column values."""

    model_config = ConfigDict(frozen=True)
    table: str
    rowid: int | None
    parent: str
    foreign_key: int


class Check(BaseModel):
    """Return capped integrity and foreign-key observations in one read snapshot."""

    model_config = ConfigDict(frozen=True)
    full: bool
    integrity: tuple[str, ...]
    foreign_keys: tuple[Violation, ...]
    limited: bool

    @computed_field
    @property
    def ok(self) -> bool:
        """Require positive integrity evidence and no sampled foreign-key errors."""
        return self.integrity == ("ok",) and not self.foreign_keys


class Backup(BaseModel):
    """Describe a complete, exclusively published standalone database copy."""

    model_config = ConfigDict(frozen=True)
    path: Path
    bytes: int
    revision: str


class Checkpoint(BaseModel):
    """Preserve SQLite's passive checkpoint counters without implying truncation."""

    model_config = ConfigDict(frozen=True)
    busy: int
    log_frames: int
    checkpointed_frames: int


class Reclaim(BaseModel):
    """Pair page observations before and after a completed native VACUUM."""

    model_config = ConfigDict(frozen=True)
    before: Storage
    after: Storage


class Reset(BaseModel):
    """Identify the retained pre-reset database and the installed empty schema."""

    model_config = ConfigDict(frozen=True)
    backup: Backup
    revision: str


class Restore(BaseModel):
    """Identify a dry-run or completed offline database restore."""

    model_config = ConfigDict(frozen=True)
    source: Path
    before_restore: Backup | None = None
    revision: str
    dry_run: bool = False


@contextmanager
def _connection(
    path: Path,
    *,
    writable: bool = False,
    seconds: int = CHECK_SECONDS,
    claimed: bool = False,
    known_schema: bool = True,
) -> Generator[sqlite3.Connection]:
    """Open an existing database with bounded SQLite work and waiting."""
    mode = "rw" if writable else "ro"
    deadline = time.monotonic() + seconds
    try:
        with (
            nullcontext() if claimed else lease(path),
            closing(
                sqlite3.connect(
                    path.resolve().as_uri() + f"?mode={mode}", uri=True, timeout=1
                )
            ) as connection,
        ):
            connection.set_progress_handler(
                lambda: int(time.monotonic() >= deadline), 1000
            )
            if known_schema:
                from apeiria.db import _schema

                _schema(connection)
            yield connection
    except (sqlite3.Error, CommandError) as exc:
        message = (
            "数据库维护未完成：文件不可用、schema 未知、数据库繁忙或超过时限；"
            "请检查文件后核对"
        )
        raise DatabaseError(message) from exc


@contextmanager
def _writer(path: Path) -> Generator[None]:
    """Exclude maintenance writers without claiming application quiescence."""
    path = path.resolve()
    try:
        with locked(path.with_name(path.name + ".maintenance"), blocking=False):
            yield
    except BlockingIOError as exc:
        message = "另一项数据库维护正在执行，请等待完成后再操作"
        raise DatabaseError(message) from exc


def _storage(connection: sqlite3.Connection, path: Path) -> Storage:
    """Measure pages from a transaction and file sizes from the current filesystem."""
    wal = path.with_name(path.name + "-wal")
    try:
        wal_bytes = wal.stat().st_size
    except FileNotFoundError:
        wal_bytes = 0
    from apeiria.db import _schema

    return Storage(
        revision=_schema(connection).revision,
        journal_mode=connection.execute("PRAGMA journal_mode").fetchone()[0],
        page_count=connection.execute("PRAGMA page_count").fetchone()[0],
        free_pages=connection.execute("PRAGMA freelist_count").fetchone()[0],
        page_size=connection.execute("PRAGMA page_size").fetchone()[0],
        database_bytes=path.stat().st_size,
        wal_bytes=wal_bytes,
    )


def storage(path: Path) -> Storage:
    """Read storage observations without initializing or migrating the database."""
    path = path.resolve()
    with _connection(path) as connection:
        connection.execute("BEGIN")
        return _storage(connection, path)


def check(path: Path, *, full: bool = False) -> Check:
    """Check physical consistency and foreign keys within a bounded read snapshot.

    Full integrity checks also verify index contents; quick checks skip those
    comparisons. Neither mode validates application-specific business rules.
    """
    with _connection(path) as connection:
        connection.execute("BEGIN")
        pragma = "integrity_check" if full else "quick_check"
        integrity = tuple(
            row[0] for row in connection.execute(f"PRAGMA {pragma}({MAX_ISSUES})")
        )
        rows = connection.execute("PRAGMA foreign_key_check").fetchmany(MAX_ISSUES + 1)
        return Check(
            full=full,
            integrity=integrity,
            foreign_keys=tuple(
                Violation(table=table, rowid=rowid, parent=parent, foreign_key=key)
                for table, rowid, parent, key in rows[:MAX_ISSUES]
            ),
            limited=len(rows) > MAX_ISSUES or len(integrity) >= MAX_ISSUES,
        )


def backup(path: Path, destination: Path) -> Backup:
    """Publish a verified SQLite backup without overwriting an existing destination.

    The copy includes committed WAL contents. Ordinary failures remove temporary
    files; failures after publication preserve the destination for inspection.
    """
    path, destination = path.resolve(), destination.absolute()
    reserved = {
        path.with_name(path.name + suffix)
        for suffix in ("", "-wal", "-shm", "-journal", ".lock", ".maintenance.lock")
    }
    if destination.resolve() in reserved:
        message = "备份目标属于源数据库文件，未覆盖"
        raise DatabaseError(message)
    _destination(destination)
    with _writer(path), _connection(path) as source:
        return _copy(source, destination)


def _raw_revision(connection: sqlite3.Connection) -> str:
    """Read a stored revision without requiring it to be a known script."""
    row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    return str(row[0]) if row else "uninitialized"


def _copy(
    source: sqlite3.Connection, destination: Path, *, verify_schema: bool = True
) -> Backup:
    """Verify and publish a copy while its caller owns the source database claim."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".backup-", dir=destination.parent
    )
    temporary = Path(temporary_name)
    os.close(descriptor)
    try:
        deadline = time.monotonic() + WRITE_SECONDS

        def progress(_status: int, _remaining: int, _total: int) -> None:
            """Bound backup retries while another SQLite writer remains busy."""
            if time.monotonic() >= deadline:
                message = "备份超过时限，未发布目标文件；请在低峰期重试"
                raise DatabaseError(message)

        with closing(sqlite3.connect(temporary)) as target:
            source.backup(target, pages=256, progress=progress, sleep=0.05)
            target.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            target.execute("PRAGMA journal_mode=DELETE")
            if target.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                message = "备份完整性检查失败，未发布目标文件"
                raise DatabaseError(message)
            if verify_schema:
                from apeiria.db import _schema

                revision = _schema(target).revision
            else:
                revision = _raw_revision(target)
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        _destination(destination)
        os.link(temporary, destination)
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return Backup(
            path=destination, bytes=destination.stat().st_size, revision=revision
        )
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            temporary.with_name(temporary.name + suffix).unlink(missing_ok=True)


def _restore_source(path: Path, source: Path) -> tuple[Path, Path]:
    """Resolve one explicit backup without accepting the live database or sidecars."""
    path = path.resolve()
    original = source.absolute()
    if not original.is_file() or original.is_symlink():
        message = "备份必须是存在的普通文件，未恢复"
        raise DatabaseError(message)
    resolved = original.resolve()
    reserved = {
        path,
        *(
            path.with_name(path.name + suffix)
            for suffix in ("-wal", "-shm", "-journal", ".lock")
        ),
    }
    if resolved in reserved:
        message = "不能把当前数据库或其配套文件当作备份，未恢复"
        raise DatabaseError(message)
    try:
        if path.exists() and resolved.samefile(path):
            message = "不能把当前数据库当作备份，未恢复"
            raise DatabaseError(message)
    except OSError as exc:
        message = "无法核对备份与当前数据库的关系，未恢复"
        raise DatabaseError(message) from exc
    return path, resolved


def _verify_restore_source(source: Path) -> str:
    """Require a readable, intact backup with a known Apeiria schema revision."""
    from apeiria.db import _schema

    try:
        with closing(
            sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as connection:
            if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                message = "备份完整性检查失败，未恢复"
                raise DatabaseError(message)  # noqa: TRY301 - one bounded validation.
            return _schema(connection).revision
    except (sqlite3.Error, CommandError, DatabaseError, OSError) as exc:
        message = "备份不是可用的 Apeiria 数据库，未恢复"
        raise DatabaseError(message) from exc


def restore(path: Path, source: Path, *, dry_run: bool = False) -> Restore:
    """Restore one verified backup after excluding every cooperating database user.

    The live database is retained as a `.before-restore-<id>.sqlite` copy before
    bytes are copied through SQLite's backup API. Failures after that point keep
    the pre-restore copy and report an uncertain result; they never claim success.
    """
    path, source = _restore_source(path, source)
    revision = _verify_restore_source(source)
    with (
        _writer(path),
        lease(path, exclusive=True),
        _connection(
            path,
            writable=not dry_run,
            seconds=WRITE_SECONDS,
            claimed=True,
        ) as target,
    ):
        if dry_run:
            return Restore(source=source, revision=revision, dry_run=True)
        destination = path.with_name(f"{path.name}.before-restore-{uuid4().hex}.sqlite")
        previous = _copy(target, destination)
        try:
            with closing(
                sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=1)
            ) as incoming:
                deadline = time.monotonic() + WRITE_SECONDS

                def progress(_status: int, _remaining: int, _total: int) -> None:
                    """Bound copy retries while preserving the pre-restore copy."""
                    if time.monotonic() >= deadline:
                        message = "数据库恢复超过时限，未确认完成"
                        raise DatabaseError(message)  # noqa: TRY301 - copy deadline.

                incoming.backup(target, pages=256, progress=progress, sleep=0.05)
            if target.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                message = "恢复后的数据库完整性检查失败"
                raise DatabaseError(message)  # noqa: TRY301 - verified outcome.
            from apeiria.db import _schema

            revision = _schema(target).revision
            return Restore(
                source=source,
                before_restore=previous,
                revision=revision,
            )
        except (DatabaseError, sqlite3.Error, OSError, KeyboardInterrupt) as exc:
            message = (
                f"数据库恢复结果未确认；恢复前副本保留在 {previous.path}。"
                "请保持停机并运行 db check 核对，勿盲目重复恢复"
            )
            raise DatabaseError(message) from exc


def _destination(path: Path) -> None:
    """Refuse old destination sidecars that could alter a newly published copy."""
    if any(
        candidate.exists() or candidate.is_symlink()
        for candidate in (
            path.with_name(path.name + suffix)
            for suffix in ("", "-wal", "-shm", "-journal")
        )
    ):
        message = "备份目标或其 SQLite 配套文件已存在，未覆盖；请使用新的文件名"
        raise DatabaseError(message)


def checkpoint(path: Path) -> Checkpoint:
    """Run one passive WAL checkpoint without forcing readers to release snapshots."""
    with _writer(path), _connection(path, writable=True) as connection:
        busy, log, completed = connection.execute(
            "PRAGMA wal_checkpoint(PASSIVE)"
        ).fetchone()
        return Checkpoint(busy=busy, log_frames=log, checkpointed_frames=completed)


def vacuum(path: Path) -> Reclaim:
    """Reclaim physical space using SQLite locking, with no application row deletion.

    Native VACUUM can block writes and needs additional disk space. Existing
    readers or writers can make it fail; no file replacement is performed here.
    """
    path = path.resolve()
    with (
        _writer(path),
        _connection(path, writable=True, seconds=WRITE_SECONDS) as connection,
    ):
        connection.execute("BEGIN")
        before = _storage(connection, path)
        connection.rollback()
        connection.execute("VACUUM")
        connection.execute("BEGIN")
        return Reclaim(before=before, after=_storage(connection, path))


def reset(path: Path) -> Reset:
    """Replace known database contents only after excluding cooperating users.

    Retain a verified pre-reset copy before mutating the source. SQLite's backup
    API writes the new baseline in place, including native journal handling.
    External tools must be stopped too; they do not obey Apeiria's file claim.
    """
    from apeiria.db import _schema, initialize

    path = path.resolve()
    with _writer(path), lease(path, exclusive=True):
        destination = path.with_name(f"{path.name}.before-reset-{uuid4().hex}.sqlite")
        with _connection(
            path,
            writable=True,
            seconds=WRITE_SECONDS,
            claimed=True,
            known_schema=False,
        ) as target:
            previous = _copy(target, destination, verify_schema=False)
            try:
                with tempfile.TemporaryDirectory(
                    prefix=".reset-", dir=path.parent
                ) as directory:
                    fresh = Path(directory) / "fresh.sqlite"
                    initialize(fresh)
                    deadline = time.monotonic() + WRITE_SECONDS

                    def progress(status: int, _remaining: int, _total: int) -> None:
                        """Bound busy retries without failing after a completed step."""
                        if (
                            status != sqlite3.SQLITE_DONE
                            and time.monotonic() >= deadline
                        ):
                            message = "数据库重建超过时限"
                            raise DatabaseError(message)  # noqa: TRY301 - report uncertainty after retaining the backup.

                    with _connection(
                        fresh, writable=True, seconds=WRITE_SECONDS
                    ) as source:
                        page_size = target.execute("PRAGMA page_size").fetchone()[0]
                        if (
                            source.execute("PRAGMA page_size").fetchone()[0]
                            != page_size
                        ):
                            source.execute(f"PRAGMA page_size={int(page_size)}")
                            source.execute("VACUUM")
                        source.backup(target, pages=256, progress=progress, sleep=0.05)
                    revision = _schema(target)
                    if revision.revision != revision.head:
                        message = "重建后的数据库不在当前 schema head"
                        raise DatabaseError(message)  # noqa: TRY301 - retain the backup on verification failure.
                    return Reset(backup=previous, revision=revision.revision)
            except (DatabaseError, sqlite3.Error, OSError, KeyboardInterrupt) as exc:
                message = (
                    f"数据库重建结果未确认；原库备份保留在 {previous.path}。"
                    "请保持停机并运行 db check 核对，勿盲目重复重建"
                )
                raise DatabaseError(message) from exc
