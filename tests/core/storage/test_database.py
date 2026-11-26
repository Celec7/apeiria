"""Verify configuration, database, backup and restore boundaries."""

import select
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import select as sa_select

from apeiria import db
from apeiria.db import maintenance
from apeiria.db.models import SessionRow


async def test_db_write_gate_serializes_and_rolls_back(tmp_path: Path) -> None:
    """Release a failed transaction before admitting the next writer."""
    path = tmp_path / "db.sqlite"
    db.initialize(path)
    database = db.Database(path)
    try:
        await database.open()
        with pytest.raises(RuntimeError):
            async with database.gate.write() as session:
                session.add(
                    SessionRow(
                        token_hash="failed",
                        credential_hash="old",
                        expires_at=1,
                    )
                )
                raise RuntimeError("abort")
        async with database.gate.write() as session:
            session.add(
                SessionRow(
                    token_hash="saved",
                    credential_hash="new",
                    expires_at=2,
                )
            )
        async with database.gate.read() as session:
            assert list(
                (await session.scalars(sa_select(SessionRow.token_hash))).all()
            ) == ["saved"]
    finally:
        await database.close()


@pytest.mark.e2e
@pytest.mark.slow
def test_cross_process_lease_blocks_maintenance(tmp_path: Path) -> None:
    """Refuse offline maintenance while another process owns the instance lease."""
    path = tmp_path / "leased.sqlite"
    db.initialize(path)
    entry = """
import asyncio
import sys
from pathlib import Path
from apeiria.db import Database

async def main():
    database = Database(Path(sys.argv[1]), instance=True)
    await database.open()
    print("ready", flush=True)
    await asyncio.sleep(60)

asyncio.run(main())
"""
    process = subprocess.Popen(
        [sys.executable, "-c", entry, str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        assert process.stdout is not None
        ready, _, _ = select.select([process.stdout], [], [], 10)
        assert ready, "child did not acquire the instance lease"
        assert process.stdout.readline().strip() == "ready"
        with pytest.raises(db.DatabaseBusyError):
            maintenance.reset(path)
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    assert maintenance.reset(path).revision == db.inspect(path).head


async def test_single_instance_app_lease(tmp_path: Path) -> None:
    """Allow one running instance while keeping offline backup available."""
    path = tmp_path / "instance.sqlite"
    db.initialize(path)
    first = db.Database(path, instance=True)
    second = db.Database(path, instance=True)
    online = db.Database(path)
    try:
        await first.open()
        with pytest.raises(db.DatabaseBusyError):
            await second.open()
        await online.open()
        backup = maintenance.backup(path, tmp_path / "backup.sqlite")
        assert backup.path == tmp_path / "backup.sqlite"
    finally:
        await online.close()
        await second.close()
        await first.close()
    reopened = db.Database(path, instance=True)
    await reopened.open()
    await reopened.close()


def test_missing_resources_do_not_mutate(tmp_path: Path) -> None:
    """Refuse maintenance on an absent database without creating it."""
    path = tmp_path / "missing.sqlite"
    for operation in (
        maintenance.storage,
        maintenance.check,
        maintenance.checkpoint,
        maintenance.vacuum,
    ):
        with pytest.raises(db.DatabaseError):
            operation(path)
        assert not path.exists()
