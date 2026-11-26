"""Sync locked candidate dependencies without touching the running environment."""

import asyncio
import shutil
import sys
from pathlib import Path

from apeiria import journal
from apeiria.process import run
from apeiria.updates.types import UpdateError

SYNC_TIMEOUT = 600


async def sync(project: Path, venv: Path | None = None) -> Path:
    """Create one isolated locked environment and return its directory."""
    target = venv if venv is not None else project / ".venv"
    uv = shutil.which("uv")
    if uv is None:
        reason = "找不到 uv，不能准备候选环境"
        raise UpdateError(reason)
    async with asyncio.timeout(SYNC_TIMEOUT):
        result = await run(
            [
                uv,
                "sync",
                "--locked",
                "--project",
                str(project),
                "--python",
                sys.executable,
            ],
            cwd=project,
            env={
                "UV_PROJECT_ENVIRONMENT": str(target),
                "UV_PYTHON_DOWNLOADS": "never",
            },
            output=journal.output,
            capture_stdout=False,
            capture_stderr=False,
        )
    if result.returncode:
        reason = "候选依赖同步失败，未停止当前实例"
        raise UpdateError(reason)
    return target
