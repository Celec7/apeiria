"""Manage explicit database initialization, migrations, and transaction resources."""

import asyncio
import glob
import sqlite3
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import ExitStack, asynccontextmanager, closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import URL, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from apeiria.db.locking import DatabaseBusyError, DatabaseError, lease
from apeiria.lifecycle import settle

__all__ = [
    "Database",
    "DatabaseBusyError",
    "DatabaseError",
    "DbWriteGate",
    "Schema",
    "initialize",
    "inspect",
    "resources",
    "upgrade",
]


def resources(path: Path) -> tuple[Path, ...]:
    """List coordination files and retained reset or restore materials.

    Preserve the supplied path spelling so callers can protect both a lexical
    alias and its resolved destination. This does not create or open resources.
    """
    backups = (
        *path.parent.glob(glob.escape(path.name) + ".before-reset-*.sqlite"),
        *path.parent.glob(glob.escape(path.name) + ".before-restore-*.sqlite"),
    )
    paths = tuple(
        database.with_name(database.name + suffix)
        for database in (path, *backups)
        for suffix in (
            "",
            "-wal",
            "-shm",
            "-journal",
            ".lock",
            ".maintenance.lock",
            ".instance.lock",
        )
    )
    return (*paths, *path.parent.glob(".reset-*"))


def _migration_config(
    connection: Connection | None, *, attachments_dir: Path | None = None
) -> AlembicConfig:
    """Build package-relative migration configuration without relying on cwd."""
    config = AlembicConfig()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["connection"] = connection
    config.attributes["attachments_dir"] = attachments_dir
    if len(ScriptDirectory.from_config(config).get_heads()) != 1:
        message = "数据库迁移必须有唯一 schema head"
        raise DatabaseError(message)
    return config


@dataclass(frozen=True)
class Schema:
    """Describe a recognized database revision without changing its schema."""

    revision: str
    head: str


def inspect(path: Path) -> Schema:
    """Read a known unique revision without initializing or upgrading the file.

    SQLite uses a read-only connection, including committed WAL contents.
    This checks schema identity, not database integrity or migration effects.
    """
    if not path.is_file():
        message = "数据库不存在，请先运行 apeiria init"
        raise DatabaseError(message)
    try:
        with (
            lease(path),
            closing(
                sqlite3.connect(
                    path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1
                )
            ) as connection,
        ):
            return _schema(connection)
    except (sqlite3.Error, CommandError) as exc:
        message = "数据库不可读、未初始化或 revision 未知，请检查文件与应用版本"
        raise DatabaseError(message) from exc


def _schema(connection: sqlite3.Connection) -> Schema:
    """Check schema identity on the same connection used by maintenance reads."""
    scripts = ScriptDirectory.from_config(_migration_config(None))
    rows = connection.execute(
        "SELECT version_num FROM alembic_version LIMIT 2"
    ).fetchall()
    if (
        len(rows) != 1
        or not isinstance(rows[0][0], str)
        or scripts.get_revision(rows[0][0]) is None
    ):
        message = "数据库必须有唯一已知 revision，请检查文件和应用版本"
        raise DatabaseError(message)
    return Schema(rows[0][0], scripts.get_heads()[0])


def initialize(path: Path) -> None:
    """Explicitly create and migrate a database, refusing existing files."""
    path = path.resolve()
    with lease(path, exclusive=True, create=True):
        try:
            with path.open("xb"):
                pass
        except FileExistsError as exc:
            message = "数据库已存在，未覆盖；已有数据库请运行 db upgrade"
            raise DatabaseError(message) from exc
        try:
            _upgrade(path, require_initialized=False)
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def upgrade(path: Path) -> None:
    """Upgrade only an existing initialized database and verify its final head."""
    with lease(path, exclusive=True):
        _upgrade(path.resolve(), require_initialized=True)


def _upgrade(path: Path, *, require_initialized: bool) -> None:
    """Validate the existing revision before permitting schema changes."""
    from sqlalchemy import create_engine

    if not path.is_file():
        message = "数据库不存在，请先运行 apeiria db init"
        raise DatabaseError(message)
    engine = create_engine(URL.create("sqlite", database=str(path)))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            config = _migration_config(
                connection, attachments_dir=path.parent / "attachments"
            )
            scripts = ScriptDirectory.from_config(config)
            if require_initialized:
                tables = (
                    connection.exec_driver_sql(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                    .scalars()
                    .all()
                )
                if "alembic_version" not in tables:
                    message = "数据库未初始化；请检查文件，不会自动接管已有数据库"
                    raise DatabaseError(message)
                revisions = (
                    connection.exec_driver_sql(
                        "SELECT version_num FROM alembic_version"
                    )
                    .scalars()
                    .all()
                )
                if len(revisions) != 1:
                    message = "数据库必须有且只有一个已知 revision"
                    raise DatabaseError(message)
                if scripts.get_revision(revisions[0]) is None:
                    message = "数据库 schema revision 无法识别"
                    raise DatabaseError(message)
            command.upgrade(config, "head")
            violations = connection.exec_driver_sql(
                "PRAGMA foreign_key_check"
            ).fetchall()
            if violations:
                message = "数据库 schema 升级后存在外键不一致"
                raise DatabaseError(message)
            actual = (
                connection.exec_driver_sql("SELECT version_num FROM alembic_version")
                .scalars()
                .all()
            )
            if actual != scripts.get_heads():
                message = "数据库 schema head 校验失败"
                raise DatabaseError(message)
    except (CommandError, SQLAlchemyError) as exc:
        message = "数据库 schema 无法识别或升级失败，请检查数据库和迁移版本"
        raise DatabaseError(message) from exc
    finally:
        engine.dispose()


class DbWriteGate:
    """Serialize application writes and keep sessions inside business boundaries."""

    def __init__(
        self,
        reads: async_sessionmaker[AsyncSession],
        writes: async_sessionmaker[AsyncSession],
        acquire: Callable[[], None],
    ) -> None:
        """Bind sessions, lazy ownership and process-local write exclusion."""
        self._reads = reads
        self._writes = writes
        self._lock = asyncio.Lock()
        self._acquire = acquire
        self._active = 0
        self._closing = False
        self._verification = False
        self._idle = asyncio.Event()
        self._idle.set()

    @asynccontextmanager
    async def _using(self) -> AsyncGenerator[None]:
        """Count admitted users until their full session cleanup has completed."""
        if self._closing:
            message = "数据库正在关闭，不再接纳新的读写"
            raise DatabaseError(message)
        self._acquire()
        self._active += 1
        self._idle.clear()
        try:
            yield
        finally:
            self._active -= 1
            if not self._active:
                self._idle.set()

    async def drain(self) -> None:
        """Stop admission and wait for readers and already admitted writers."""
        self._closing = True
        await self._idle.wait()

    @asynccontextmanager
    async def read(self) -> AsyncGenerator[AsyncSession]:
        """Open a transactional read session with one stable SQLite snapshot."""
        async with self._using(), self._reads() as session:
            await session.begin()
            yield session

    def begin_verification(self) -> None:
        """Reject business writes until a successor update is committed."""
        self._verification = True

    def allow_writes(self) -> None:
        """Re-open business writes after the update gate commits."""
        self._verification = False

    @asynccontextmanager
    async def write(self) -> AsyncGenerator[AsyncSession]:
        """Commit one serialized immediate write or roll it back before release."""
        if self._verification:
            message = "应用更新验证中，暂不写入业务数据"
            raise DatabaseError(message)
        async with self._using(), self._lock, self._writes.begin() as session:
            yield session


class Database:
    """Own the asynchronous engine and database transaction gate."""

    def __init__(self, path: Path, *, instance: bool = False) -> None:
        """Prepare connections without initializing or opening the database."""
        self._path = path.resolve()
        self._instance = instance
        self._leases: ExitStack | None = None
        self._closing: asyncio.Task[None] | None = None
        self.engine = create_async_engine(
            URL.create(
                "sqlite+aiosqlite",
                database=f"file:{quote(str(self._path))}",
                query={"mode": "rw", "uri": "true"},
            ),
        )
        event.listen(self.engine.sync_engine, "connect", _configure_connection)
        event.listen(self.engine.sync_engine, "begin", _begin_transaction)
        writes = self.engine.execution_options(sqlite_immediate=True)
        self.gate = DbWriteGate(
            async_sessionmaker(self.engine, expire_on_commit=False),
            async_sessionmaker(writes, expire_on_commit=False),
            self._acquire,
        )

    @property
    def path(self) -> Path:
        """Return the fixed database path, independent of later config saves."""
        return self._path

    def _acquire(self) -> None:
        """Claim shared database access and an exclusive runtime instance lease."""
        if self._leases is not None:
            return
        leases = ExitStack()
        try:
            leases.enter_context(lease(self._path))
            if self._instance:
                leases.enter_context(
                    lease(self._path, exclusive=True, suffix=".instance.lock")
                )
        except BaseException:
            leases.close()
            raise
        self._leases = leases

    async def open(self) -> None:
        """Verify a connection to an already initialized database."""
        async with self.gate.read() as session:
            await session.execute(text("SELECT 1"))

    async def close(self) -> None:
        """Drain admitted sessions and release connections before the database claim."""
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await settle(self._closing)

    async def _close(self) -> None:
        """Finish resource disposal even if a close waiter is cancelled."""
        await self.gate.drain()
        await self.engine.dispose()
        if self._leases is not None:
            self._leases.close()
            self._leases = None


class _AsyncAdaptedConnection(Protocol):
    """Expose the asynchronous handoff available in SQLAlchemy connect events."""

    isolation_level: str | None

    def cursor(self) -> Any:
        """Return the DBAPI cursor used for SQLite pragmas."""

    def run_async(self, callable_: Callable[[Any], Awaitable[Any]]) -> Any:
        """Run one awaitable against the underlying aiosqlite connection."""


def _configure_connection(connection: _AsyncAdaptedConnection, _record: object) -> None:
    """Enable WAL, referential integrity and bounded waiting on each connection."""
    connection.isolation_level = None
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA journal_mode=WAL")
        mode = cursor.fetchone()
        if mode is None or mode[0] != "wal":
            message = "数据库无法进入 WAL 模式，请检查文件权限与文件系统支持"
            raise DatabaseError(message)
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()
    try:
        import sqlite_vec
    except ImportError:
        return
    try:
        connection.run_async(
            lambda raw: _load_sqlite_vec(raw, sqlite_vec.loadable_path())
        )
    except Exception as exc:  # noqa: BLE001 - optional feature must not disable SQLite.
        from nonebot.log import logger

        logger.warning(
            "可选 sqlite-vec 扩展无法在当前连接加载 ({})", type(exc).__name__
        )


def _begin_transaction(connection: Connection) -> None:
    """Start an ordinary read or an immediate write transaction explicitly."""
    immediate = connection.get_execution_options().get("sqlite_immediate", False)
    connection.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")


async def _load_sqlite_vec(connection: Any, extension_path: str) -> None:
    """Load the optional vector extension on one aiosqlite-owned connection."""
    await connection.enable_load_extension(True)  # noqa: FBT003
    try:
        await connection.load_extension(extension_path)
    finally:
        await connection.enable_load_extension(False)  # noqa: FBT003
