"""Apply or revert one prepared Git update after the old process has stopped."""

import asyncio
import shutil
import sys
from pathlib import Path

from apeiria.db import maintenance
from apeiria.extensions.environment.environment import Environment
from apeiria.process import run
from apeiria.updates.inspect.git import GIT_ENV, Repository
from apeiria.updates.records import history
from apeiria.updates.records.model import UpdateRecord
from apeiria.updates.types import UpdateError

DIST = Path("webui/dist")


async def sync(repository: Repository, descriptor: int) -> None:
    """Synchronize the checkout's locked default Python environment."""
    uv = shutil.which("uv")
    if uv is None:
        raise UpdateError("找不到 uv，不能更新应用环境")  # noqa: TRY003
    async with asyncio.timeout(600):
        result = await run(
            [
                uv,
                "sync",
                "--locked",
                "--project",
                str(repository.root),
                "--python",
                sys.executable,
            ],
            cwd=repository.root,
            env={
                "UV_PROJECT_ENVIRONMENT": str(repository.root / ".venv"),
                "UV_PYTHON_DOWNLOADS": "never",
            },
            pass_fds=(descriptor,),
        )
    if result.returncode:
        raise UpdateError("应用锁定依赖同步失败")


async def _checkout(repository: Repository, commit: str) -> None:
    """Move a clean worktree to one exact commit without overwriting ignored files."""
    current = await repository.status()
    if current.head == commit:
        return
    result = await run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "submodule.recurse=false",
            "checkout",
            "--no-overwrite-ignore",
            "--detach",
            commit,
            "--",
        ],
        cwd=repository.root,
        env=GIT_ENV,
    )
    if result.returncode:
        raise UpdateError("切换更新 commit 失败，未继续执行")  # noqa: TRY003


def _install_dist(root: Path, source: Path | None) -> None:
    """Replace the local frontend directory after the application has stopped."""
    target = root / DIST
    staging = target.with_name(".dist-staging")
    shutil.rmtree(staging, ignore_errors=True)
    if source is None:
        shutil.rmtree(target, ignore_errors=True)
        return
    shutil.copytree(source, staging)
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)


def _backup_dist(root: Path, destination: Path) -> Path | None:
    """Retain the previous local frontend bytes without following symlinks."""
    source = root / DIST
    if not source.is_dir():
        return None
    shutil.copytree(source, destination)
    return destination


async def snapshot(root: Path, record: UpdateRecord) -> UpdateRecord:
    """Create the recovery bundle before any source or frontend bytes change."""
    update_dir = history.directory(root, record.id)
    update_dir.mkdir(parents=True, exist_ok=True)
    from apeiria import config

    database = root / config.load(root / "data/config.yaml").config.apeiria.database
    backup = await asyncio.to_thread(
        maintenance.backup, database, update_dir / "database.sqlite"
    )
    previous = await asyncio.to_thread(_backup_dist, root, update_dir / "previous-dist")
    return history.update(
        root,
        record,
        phase="applying",
        database_backup=backup.path,
        previous_dist=previous,
    )


async def install(root: Path, record: UpdateRecord, descriptor: int) -> UpdateRecord:
    """Switch source, locked environment and prepared frontend to the target."""
    repository = Repository(root)
    await _checkout(repository, record.target_commit)
    await sync(repository, descriptor)
    await Environment(root).reconcile()
    _install_dist(root, record.frontend_dist)
    return history.update(root, record, phase="verifying")


async def rollback(
    root: Path, record: UpdateRecord, descriptor: int, *, restore_database: bool
) -> UpdateRecord:
    """Restore source, environment, frontend and optional SQLite facts."""
    repository = Repository(root)
    await _checkout(repository, record.base_commit)
    await sync(repository, descriptor)
    await Environment(root).reconcile()
    _install_dist(root, record.previous_dist)
    if restore_database and record.database_backup is not None:
        from apeiria import config

        database = root / config.load(root / "data/config.yaml").config.apeiria.database
        await asyncio.to_thread(
            maintenance.restore, database, record.database_backup, dry_run=False
        )
    return history.update(root, record, phase="rolled_back")
