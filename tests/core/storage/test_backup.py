"""Verify configuration, database, backup and restore boundaries."""

import asyncio
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from apeiria import config, db
from apeiria.admin import set_password
from apeiria.db import maintenance
from apeiria.db.backups import AutomaticBackups


def test_reset_backup_and_restore(tmp_path: Path) -> None:
    """Retain old facts in the reset backup and install the current schema."""
    path = tmp_path / "application.sqlite"
    db.initialize(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE preserved (value TEXT)")
        connection.execute("INSERT INTO preserved VALUES ('old facts')")
    result = maintenance.reset(path)
    assert result.revision == db.inspect(path).head
    with closing(sqlite3.connect(result.backup.path)) as previous:
        assert previous.execute("SELECT * FROM preserved").fetchall() == [
            ("old facts",)
        ]
    with closing(sqlite3.connect(path)) as current:
        assert (
            current.execute(
                "SELECT name FROM sqlite_master WHERE name='preserved'"
            ).fetchall()
            == []
        )
    assert maintenance.check(path, full=True).ok


@pytest.mark.e2e
@pytest.mark.slow
def test_backup_restore_after_wal_crash(tmp_path: Path) -> None:
    """Preserve committed WAL rows when the writer exits without closing SQLite."""
    path = tmp_path / "application.sqlite"
    db.initialize(path)
    entry = """
import os, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.execute('PRAGMA journal_mode=WAL')
connection.execute('CREATE TABLE retained (value TEXT)')
connection.execute("INSERT INTO retained VALUES ('committed in WAL')")
connection.commit()
os._exit(0)
"""
    subprocess.run([sys.executable, "-c", entry, str(path)], check=True, timeout=10)
    assert path.with_name(path.name + "-wal").stat().st_size > 0
    result = maintenance.reset(path)
    with closing(sqlite3.connect(result.backup.path)) as connection:
        assert connection.execute("SELECT * FROM retained").fetchall() == [
            ("committed in WAL",)
        ]
    assert maintenance.check(path, full=True).ok


async def test_automatic_backup_retention(tmp_path: Path) -> None:
    """Keep only the newest successful snapshots and never back up attachments."""
    root = tmp_path / "instance"
    config.initialize(root / "data/config.yaml")
    set_password(root / "data/admin.json", "admin", "password", create=True)
    database = root / "data/apeiria.db"
    db.initialize(database)
    (root / "data/attachments").mkdir()
    (root / "data/attachments/blob").write_bytes(b"not-backed-up")

    for index in range(8):
        created = 1_000 + index
        owner = AutomaticBackups(
            database,
            root,
            interval_ms=0,
            retention=7,
            clock=lambda created=created: created,
        )
        await owner.start()
        try:
            deadline = asyncio.get_running_loop().time() + 5
            while True:
                manifests = list((root / "data/backups/auto").glob("*/manifest.json"))
                values = [
                    json.loads(path.read_text(encoding="utf-8"))["created_at_ms"]
                    for path in manifests
                ]
                if created in values:
                    break
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(0.01)
        finally:
            await owner.close()

    snapshots = sorted((root / "data/backups/auto").iterdir())
    assert len(snapshots) == 7
    latest = snapshots[-1]
    assert (latest / "database.sqlite").is_file()
    assert (latest / "config.yaml").is_file()
    assert (latest / "admin.json").is_file()
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["database_revision"]
    assert set(manifest["files"]) == {"database.sqlite", "config.yaml", "admin.json"}
    assert not (latest / "attachments").exists()
    assert not (latest / "apeiria.db").exists()


def test_restore_replaces_database_and_rejects_live_or_invalid_source(
    tmp_path: Path,
) -> None:
    """Restore a verified backup and reject unsafe sources."""
    path = tmp_path / "application.sqlite"
    db.initialize(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE retained (value TEXT)")
        connection.execute("INSERT INTO retained VALUES ('preserved')")
    source = tmp_path / "snapshot.sqlite"
    maintenance.backup(path, source)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE retained SET value='changed'")
    before = path.read_bytes()
    dry = maintenance.restore(path, source, dry_run=True)
    assert dry.dry_run is True
    assert dry.before_restore is None
    assert path.read_bytes() == before

    from apeiria.files import locked

    with locked(path), pytest.raises(db.DatabaseBusyError):
        maintenance.restore(path, source)
    with pytest.raises(db.DatabaseError, match="当前数据库"):
        maintenance.restore(path, path)
    broken = tmp_path / "broken.sqlite"
    broken.write_text("not sqlite")
    with pytest.raises(db.DatabaseError, match="可用的 Apeiria"):
        maintenance.restore(path, broken)

    result = maintenance.restore(path, source)
    assert result.dry_run is False
    assert result.before_restore is not None
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT value FROM retained").fetchone() == (
            "preserved",
        )
    with closing(sqlite3.connect(result.before_restore.path)) as connection:
        assert connection.execute("SELECT value FROM retained").fetchone() == (
            "changed",
        )
    assert maintenance.check(path, full=True).ok
    assert result.before_restore.path in db.resources(path)
