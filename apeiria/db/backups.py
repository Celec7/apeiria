"""Own bounded automatic snapshots of the database and configuration."""

import asyncio
import hashlib
import json
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from nonebot.log import logger

from apeiria.db import maintenance

INTERVAL_MS = 24 * 60 * 60 * 1000
CHECK_INTERVAL_SECONDS = 60 * 60
RETENTION = 7
SNAPSHOT_DIRECTORY = "data/backups/auto"
CONFIG_FILES = ("config.yaml", "admin.json")


class AutomaticBackups:
    """Create and prune daily database plus configuration snapshots."""

    def __init__(
        self,
        database: Path,
        root: Path,
        *,
        interval_ms: int = INTERVAL_MS,
        retention: int = RETENTION,
        clock: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
    ) -> None:
        """Bind the database, data root and bounded snapshot policy."""
        self._database = database.resolve()
        self._root = root
        self._directory = root / SNAPSHOT_DIRECTORY
        self._interval_ms = interval_ms
        self._retention = retention
        self._clock = clock
        self._task: asyncio.Task[None] | None = None
        self._work: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Start one background snapshot loop."""
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def close(self) -> None:
        """Stop scheduling and join an active snapshot before database release."""
        work = self._work
        if work is not None:
            await asyncio.gather(work, return_exceptions=True)
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        """Check due work once per hour without retrying a failed snapshot."""
        while True:
            try:
                if self._due():
                    self._work = asyncio.create_task(
                        asyncio.to_thread(self._create_sync)
                    )
                    try:
                        await asyncio.shield(self._work)
                    finally:
                        self._work = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep the application alive.
                logger.exception("Automatic database backup failed: {}", exc)
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)

    def _due(self) -> bool:
        """Report whether no successful snapshot exists within the interval."""
        snapshots = self._snapshots()
        return not snapshots or snapshots[0][0] + self._interval_ms <= self._clock()

    def _snapshots(self) -> list[tuple[int, Path]]:
        """Read published snapshots in newest-first order without trusting names."""
        if not self._directory.exists():
            return []
        values: list[tuple[int, Path]] = []
        for path in self._directory.iterdir():
            manifest = path / "manifest.json"
            if not path.is_dir() or not manifest.is_file():
                continue
            try:
                value = json.loads(manifest.read_text(encoding="utf-8"))
                created = int(value["created_at_ms"])
            except OSError, ValueError, KeyError, TypeError:
                continue
            values.append((created, path))
        return sorted(values, key=lambda item: item[0], reverse=True)

    def _create_sync(self) -> None:
        """Publish one complete snapshot and prune only after success."""
        self._directory.mkdir(parents=True, exist_ok=True)
        self._directory.chmod(0o700)
        temporary = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=self._directory))
        temporary.chmod(0o700)
        try:
            database = maintenance.backup(self._database, temporary / "database.sqlite")
            files: dict[str, dict[str, int | str]] = {
                "database.sqlite": {
                    "bytes": database.bytes,
                    "sha256": _digest(temporary / "database.sqlite"),
                }
            }
            for name in CONFIG_FILES:
                source = self._root / "data" / name
                target = temporary / name
                shutil.copyfile(source, target)
                target.chmod(0o600)
                files[name] = {
                    "bytes": target.stat().st_size,
                    "sha256": _digest(target),
                }
            manifest = {
                "created_at_ms": self._clock(),
                "database_revision": database.revision,
                "files": files,
            }
            (temporary / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            (temporary / "manifest.json").chmod(0o600)
            target = self._directory / f"{manifest['created_at_ms']}-{uuid4().hex[:8]}"
            temporary.rename(target)
            target.chmod(0o700)
            self._prune()
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    def _prune(self) -> None:
        """Keep the newest successful snapshots up to the configured bound."""
        for _, path in self._snapshots()[self._retention :]:
            shutil.rmtree(path, ignore_errors=True)


def _digest(path: Path) -> str:
    """Hash one small or streamed snapshot file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
