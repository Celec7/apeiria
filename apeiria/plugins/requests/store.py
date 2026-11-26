"""Own a small SQLite store and atomic request transitions."""

import asyncio
import fcntl
import os
import re
import sqlite3
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from apeiria.messaging.adapters.request_contracts import (
    Decision,
    Incoming,
    RequestError,
)

from .models import Notice, Request, State

SCHEMA_VERSION = 1
APPLICATION_ID = int.from_bytes(b"APRQ", "big")
RETENTION_MS = 7 * 24 * 60 * 60 * 1000
PRUNE_BATCH = 100
MAX_PRUNE_BATCH = 1000
SCHEMA = """
CREATE TABLE requests (
    id TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE actions (
    source TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id)
        ON DELETE CASCADE, value TEXT NOT NULL
);
CREATE TABLE notices (
    request_id TEXT NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
    target TEXT NOT NULL, stage TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY(request_id,target,stage)
);
"""


def now() -> int:
    """Return wall time for retained completion and freshness boundaries."""
    return time.time_ns() // 1_000_000


class Store:
    """Serialize owned workers and hold one process lease until all work settles."""

    def __init__(self, path: Path) -> None:
        """Bind a plugin-local file without initializing application resources."""
        self.path = path
        self._lease: BinaryIO | None = None
        self._lock = asyncio.Lock()
        self._closed = True

    async def start(self) -> None:
        """Validate this database before recovering interrupted native effects."""
        if self._lease is not None:
            return
        self._closed = False
        try:
            await self._run(self._initialize)
        except BaseException:
            await self.close()
            raise

    def _initialize(self, connection: sqlite3.Connection) -> None:
        """Initialize only an empty file and reject foreign or newer schemas."""
        identity = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        if not tables and identity == version == 0:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    connection.execute(statement)
            connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        elif identity != APPLICATION_ID or version != SCHEMA_VERSION:
            raise RequestError("申请存储格式不受支持，原文件已保留")
        _prune(connection, PRUNE_BATCH)
        for row in connection.execute("SELECT value FROM requests").fetchall():
            value = Request.model_validate_json(row[0])
            if value.state == "processing" or (
                value.state == "pending" and value.automatic
            ):
                value = Request.model_validate(
                    value.model_dump()
                    | {
                        "state": "unknown" if value.state == "processing" else "failed",
                        "error": "上次处理未确认，请核对平台"
                        if value.state == "processing"
                        else "自动处理尚未开始，请人工处理",
                    }
                )
                _save(connection, value)
                _notices(connection, value)
        for row in connection.execute(
            "SELECT value FROM notices ORDER BY rowid"
        ).fetchall():
            notice = Notice.model_validate_json(row[0])
            if notice.state == "sending":
                _save_notice(connection, notice.model_copy(update={"state": "unknown"}))

    async def close(self) -> None:
        """Stop admission and release the process lease after workers have settled."""
        self._closed = True
        async with self._lock:
            if self._lease is not None:
                self._lease.close()
                self._lease = None

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection]:
        """Keep connection creation, transactions and closing in one worker thread."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self._lease is None:
            lease = self.path.with_suffix(self.path.suffix + ".lock").open("a+b")
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                lease.close()
                raise
            self._lease = lease
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    async def _run[T](self, operation: Callable[[sqlite3.Connection], T]) -> T:
        """Join a finite SQLite worker before releasing transaction ownership."""
        async with self._lock:
            if self._closed:
                raise RequestError("申请存储当前不可用")

            def execute() -> T:
                """Run one atomic operation without sharing its connection."""
                with self._connection() as connection:
                    return operation(connection)

            worker = asyncio.create_task(asyncio.to_thread(execute))
            cancelled = False
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    cancelled = True
            result = worker.result()
            if cancelled:
                raise asyncio.CancelledError
            return result

    async def capture(
        self, incoming: Incoming, *, automatic: bool, targets: tuple[str, ...]
    ) -> tuple[Request, bool]:
        """Insert one stable identity and its first unsent notification intents."""

        def write(connection: sqlite3.Connection) -> tuple[Request, bool]:
            """Deduplicate before any external approval or notice can begin."""
            row = connection.execute(
                "SELECT value FROM requests WHERE id=?", (incoming.identity,)
            ).fetchone()
            if row is not None:
                previous = Request.model_validate_json(row[0])
                if (
                    previous.platform,
                    previous.bot,
                    previous.kind,
                    previous.key,
                    previous.user,
                    previous.group,
                    previous.invited,
                ) != (
                    incoming.platform,
                    incoming.bot,
                    incoming.kind,
                    incoming.key,
                    incoming.user,
                    incoming.group,
                    incoming.invited,
                ):
                    raise RequestError("申请摘要冲突，原记录已保留")
                return previous, False
            value = Request(
                **incoming.model_dump(),
                id=incoming.identity,
                created_at_ms=now(),
                automatic=automatic and incoming.kind == "friend",
                targets=targets,
            )
            _save(connection, value)
            if not value.automatic:
                _notices(connection, value)
            return value, True

        return await self._run(write)

    async def get(self, prefix: str, *, platform: str | None = None) -> Request:
        """Resolve a unique hexadecimal prefix across retained completed records too."""
        if re.fullmatch(r"[0-9a-fA-F]{7,40}", prefix) is None:
            raise RequestError("申请编号需要至少7位十六进制摘要")

        def read(connection: sqlite3.Connection) -> Request:
            """Refuse ambiguity before narrowing to actionable states."""
            rows = connection.execute(
                "SELECT value FROM requests WHERE id LIKE ?", (prefix.lower() + "%",)
            ).fetchall()
            values = [Request.model_validate_json(row[0]) for row in rows]
            if not values:
                raise RequestError("未找到该申请，记录可能已清理")
            if len(values) != 1:
                raise RequestError(
                    "编号不唯一，请使用更长摘要："
                    + "、".join(value.id for value in values)
                )
            if platform is not None and values[0].platform != platform:
                raise RequestError("申请来源平台与当前命令不一致")
            return values[0]

        return await self._run(read)

    async def list(self, *, platform: str | None = None) -> tuple[Request, ...]:
        """Read retained requests in chronological order without exposing SQL rows."""

        def read(connection: sqlite3.Connection) -> tuple[Request, ...]:
            """Return validated values for the selected native platform."""
            values = [
                Request.model_validate_json(row[0])
                for row in connection.execute("SELECT value FROM requests")
            ]
            return tuple(
                sorted(
                    (
                        value
                        for value in values
                        if platform is None or value.platform == platform
                    ),
                    key=lambda value: (value.created_at_ms, value.id),
                )
            )

        return await self._run(read)

    async def abbreviate(self, identity: str) -> str:
        """Extend the default seven-character display prefix until it is unique."""

        def read(connection: sqlite3.Connection) -> str:
            """Include terminal records when determining current prefix ambiguity."""
            identities = [
                row[0] for row in connection.execute("SELECT id FROM requests")
            ]
            for size in range(7, len(identity) + 1):
                prefix = identity[:size]
                if sum(value.startswith(prefix) for value in identities) <= 1:
                    return prefix
            raise RequestError("申请摘要冲突")

        return await self._run(read)

    async def claim(self, identity: str, decision: Decision) -> tuple[Request, bool]:
        """Claim a pending request once and deduplicate native operator messages."""

        def write(connection: sqlite3.Connection) -> tuple[Request, bool]:
            """Persist intent before permitting a native external effect."""
            value = _get(connection, identity)
            previous = connection.execute(
                "SELECT request_id,value FROM actions WHERE source=?",
                (decision.source,),
            ).fetchone()
            if previous is not None:
                if previous != (identity, decision.model_dump_json()):
                    raise RequestError("同一条操作消息内容不一致，未再次执行")
                return value, False
            if value.state not in {"pending", "failed"}:
                return value, False
            if decision.action not in {"approve", "reject"}:
                raise RequestError("审批动作无效")
            value = Request.model_validate(
                value.model_dump()
                | {
                    "state": "processing",
                    "actor": decision.actor,
                    "error": None,
                    "revision": value.revision + 1,
                }
            )
            connection.execute(
                "INSERT INTO actions VALUES (?,?,?)",
                (
                    decision.source,
                    identity,
                    decision.model_dump_json(),
                ),
            )
            _save(connection, value)
            return value, True

        return await self._run(write)

    async def finish(
        self,
        identity: str,
        state: State,
        *,
        error: str | None = None,
        actor: str | None = None,
    ) -> Request:
        """Commit a claimed result together with any required notification intents."""

        def write(connection: sqlite3.Connection) -> Request:
            """Never report a result before its durable transaction completes."""
            value = _get(connection, identity)
            if value.state != "processing":
                raise RequestError("申请并非处理中，未覆盖结果")
            value = Request.model_validate(
                value.model_dump()
                | {
                    "state": state,
                    "actor": actor or value.actor,
                    "error": error,
                    "completed_at_ms": now()
                    if state in {"approved", "rejected", "expired"}
                    else None,
                }
            )
            _save(connection, value)
            _notices(connection, value)
            return value

        return await self._run(write)

    async def prune(self, *, limit: int = PRUNE_BATCH) -> int:
        """Delete a bounded page of seven-day terminal records and their links."""
        if not 1 <= limit <= MAX_PRUNE_BATCH:
            raise RequestError("申请清理批次大小无效")
        return await self._run(lambda connection: _prune(connection, limit))

    async def describe(
        self, identity: str, user_name: str | None, group_name: str | None
    ) -> Request:
        """Update optional display snapshots without replacing concurrent outcomes."""

        def write(connection: sqlite3.Connection) -> Request:
            """Read current facts before applying only presentation fields."""
            value = _get(connection, identity).model_copy(
                update={
                    "user_name": user_name,
                    "group_name": group_name,
                }
            )
            _save(connection, value)
            return value

        return await self._run(write)

    async def reconcile(self, identity: str, decision: Decision) -> Request:
        """Record a keyed human platform check without an external approval call."""
        if decision.action not in {"pending", "approved", "rejected", "expired"}:
            raise RequestError("核对结果无效")

        def write(connection: sqlite3.Connection) -> Request:
            """Do not let an old duplicate check unlock a newer uncertain action."""
            value = _get(connection, identity)
            previous = connection.execute(
                "SELECT request_id,value FROM actions WHERE source=?",
                (decision.source,),
            ).fetchone()
            if previous is not None:
                if previous != (identity, decision.model_dump_json()):
                    raise RequestError("同一条核对消息内容不一致，未改写结果")
                return value
            if value.state in {"processing", "approved", "rejected", "expired"}:
                return value
            connection.execute(
                "INSERT INTO actions VALUES (?,?,?)",
                (
                    decision.source,
                    identity,
                    decision.model_dump_json(),
                ),
            )
            value = Request.model_validate(
                value.model_dump()
                | {
                    "state": decision.action,
                    "actor": decision.actor,
                    "error": None,
                    "revision": value.revision + 1,
                    "completed_at_ms": None if decision.action == "pending" else now(),
                }
            )
            _save(connection, value)
            if value.state != "pending":
                _notices(connection, value)
            return value

        return await self._run(write)

    async def waiting(self) -> tuple[Notice, ...]:
        """Read only notice intents that have never begun a remote attempt."""
        return await self._run(
            lambda connection: tuple(
                notice
                for row in connection.execute(
                    "SELECT value FROM notices ORDER BY rowid"
                )
                if (notice := Notice.model_validate_json(row[0])).state == "waiting"
            )
        )

    async def claim_notice(self, notice: Notice) -> bool:
        """Commit a single sending claim before calling a platform API."""

        def write(connection: sqlite3.Connection) -> bool:
            """Exclude settled or uncertain attempts from automatic replay."""
            row = connection.execute(
                "SELECT value FROM notices WHERE request_id=? AND target=? AND stage=?",
                (notice.request, notice.target, notice.stage),
            ).fetchone()
            if row is None or Notice.model_validate_json(row[0]).state != "waiting":
                return False
            _save_notice(connection, notice.model_copy(update={"state": "sending"}))
            return True

        return await self._run(write)

    async def finish_notice(self, notice: Notice) -> None:
        """Persist confirmed delivery or uncertainty independently of request state."""

        def write(connection: sqlite3.Connection) -> None:
            """Plan a changed result if initial delivery raced a completed decision."""
            _save_notice(connection, notice)
            value = _get(connection, notice.request)
            if notice.stage == "initial" and notice.state == "sent":
                _notices(connection, value)

        await self._run(write)

    async def notice_request(
        self, platform: str, bot: str, target: str, message: str
    ) -> Request | None:
        """Resolve only confirmed notices in the same physical private conversation."""

        def read(connection: sqlite3.Connection) -> Request | None:
            """Exclude collisions across recipients, platforms and Bot accounts."""
            identities = set()
            for row in connection.execute(
                "SELECT value FROM notices WHERE target=?", (target,)
            ):
                notice = Notice.model_validate_json(row[0])
                if notice.state == "sent" and message in notice.messages:
                    value = _get(connection, notice.request)
                    if value.platform == platform and value.bot == bot:
                        identities.add(value.id)
            if len(identities) > 1:
                raise RequestError("通知关联不唯一，请使用申请编号")
            return _get(connection, identities.pop()) if identities else None

        return await self._run(read)


def _get(connection: sqlite3.Connection, identity: str) -> Request:
    """Read a complete retained request inside its current transaction."""
    row = connection.execute(
        "SELECT value FROM requests WHERE id=?", (identity,)
    ).fetchone()
    if row is None:
        raise RequestError("申请记录已不存在")
    return Request.model_validate_json(row[0])


def _save(connection: sqlite3.Connection, value: Request) -> None:
    """Publish one validated aggregate without duplicating mutable outcome fields."""
    connection.execute(
        "INSERT INTO requests VALUES (?,?) "
        "ON CONFLICT(id) DO UPDATE SET value=excluded.value",
        (value.id, value.model_dump_json()),
    )


def _save_notice(connection: sqlite3.Connection, value: Notice) -> None:
    """Publish a delivery fact under its immutable stage and recipient."""
    connection.execute(
        """INSERT INTO notices VALUES (?,?,?,?)
        ON CONFLICT(request_id,target,stage) DO UPDATE SET value=excluded.value""",
        (value.request, value.target, value.stage, value.model_dump_json()),
    )


def _notices(connection: sqlite3.Connection, value: Request) -> None:
    """Plan initial or result delivery using confirmed original notice recipients."""
    initial = [
        Notice.model_validate_json(row[0])
        for row in connection.execute(
            "SELECT value FROM notices WHERE request_id=? AND stage='initial'",
            (value.id,),
        )
    ]
    targets = {
        notice.target
        for notice in initial
        if notice.state == "sent"
        and value.revision > notice.revision
        and value.state not in {"pending", "processing"}
    }
    stage = f"result.{value.revision}"
    if not initial and not (value.automatic and value.state == "approved"):
        targets = set(value.targets)
        stage = "initial"
    for target in sorted(targets, key=lambda target: (target != value.actor, target)):
        notice = Notice(
            request=value.id,
            target=target,
            stage=stage,
            revision=value.revision,
            outcome=value.state,
            actor=value.actor,
            detail=value.error,
        )
        connection.execute(
            "INSERT OR IGNORE INTO notices VALUES (?,?,?,?)",
            (
                value.id,
                target,
                stage,
                notice.model_dump_json(),
            ),
        )


def _prune(connection: sqlite3.Connection, limit: int) -> int:
    """Protect unknown approvals and sending notices while deleting finished facts."""
    rows = connection.execute(
        """
        SELECT r.id FROM requests r
        WHERE json_extract(r.value,'$.state') IN ('approved','rejected','expired')
          AND json_extract(r.value,'$.completed_at_ms') <= ?
          AND NOT EXISTS (
            SELECT 1 FROM notices n WHERE n.request_id=r.id
              AND json_extract(n.value,'$.state')='sending'
          )
        ORDER BY json_extract(r.value,'$.completed_at_ms'),r.id LIMIT ?
    """,
        (now() - RETENTION_MS, limit),
    ).fetchall()
    for (identity,) in rows:
        _get(connection, identity)
        connection.execute("DELETE FROM requests WHERE id=?", (identity,))
    return len(rows)
