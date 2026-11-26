"""Prepare and verify an isolated candidate checkout before shutdown."""

import asyncio
import os
import shutil
import sqlite3
import tempfile
import tomllib
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from nonebot.log import logger
from pydantic import TypeAdapter, ValidationError

from apeiria import config, journal
from apeiria.extensions import ExtensionError, shared_versions
from apeiria.extensions.environment.environment import Environment
from apeiria.process import run
from apeiria.updates.execution import environment
from apeiria.updates.inspect.git import GIT_ENV, Repository
from apeiria.updates.types import (
    PREFLIGHT_REPORT_ENV,
    PREFLIGHT_REPORT_PATH,
    CandidateInputs,
    CandidatePluginFailure,
    UpdateError,
)

APPLICATION_NAME = "apeiria_bot"
CANDIDATE_TIMEOUT = 180
EXTENSION_SYNC_TIMEOUT = 360
COMMAND_TIMEOUT = 120
_PLUGIN_FAILURES = TypeAdapter(tuple[CandidatePluginFailure, ...])
_MAX_REPORT = 65536


def applies(root: Path) -> bool:
    """Report whether this checkout is the Apeiria application itself."""
    try:
        project = tomllib.loads((root / "pyproject.toml").read_text())
    except OSError, tomllib.TOMLDecodeError:
        return False
    metadata = project.get("project")
    return isinstance(metadata, dict) and metadata.get("name") == APPLICATION_NAME


def inputs(root: Path) -> CandidateInputs:
    """Read the saved configuration and extension project revisions."""
    return CandidateInputs(
        config_revision=config.read(root / "data/config.yaml").revision,
        extension_revision=Environment(root).revision(),
    )


def inputs_stale(root: Path, retained: CandidateInputs | None) -> bool:
    """Require a fresh candidate when its prepared runtime inputs changed."""
    if retained is None:
        return applies(root)
    try:
        return inputs(root) != retained
    except config.ConfigError, OSError:
        return True


class RepositoryOwner(Protocol):
    """Expose the checkout owned by the preview caller."""

    repository: Repository


async def prepare(
    updates: RepositoryOwner,
    target: str,
    *,
    frontend: Callable[[Path], Awaitable[None]] | None = None,
) -> CandidateInputs:
    """Start an isolated candidate and raise when it cannot become healthy."""
    repository = updates.repository
    temp = Path(tempfile.mkdtemp(prefix="apeiria-candidate-"))
    worktree = temp / "app"
    try:
        await _command(repository, "worktree", "add", "--detach", str(worktree), target)
        snapshot = await _copy_home(repository.root, worktree)
        venv = worktree / ".venv"
        await _sync(worktree, venv)
        await _prepare_extensions(worktree, venv)
        if frontend is not None:
            await frontend(worktree)
        await _preflight(worktree, venv)
    finally:
        await _cleanup(repository, worktree, temp)
    return snapshot


async def _command(repository: Repository, *args: str) -> None:
    """Run one bounded candidate Git mutation without repository hooks."""
    result = await run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "submodule.recurse=false",
            *args,
        ],
        cwd=repository.root,
        env=GIT_ENV,
        output=journal.output,
        capture_stdout=False,
        capture_stderr=False,
        timeout=COMMAND_TIMEOUT,
    )
    if result.returncode:
        reason = f"Git {args[0]} 失败（退出码 {result.returncode}）"
        raise UpdateError(reason)


async def _copy_home(root: Path, worktree: Path) -> CandidateInputs:
    """Copy runtime configuration and a live database snapshot into the candidate."""
    source = root / "data"
    data = worktree / "data"
    data.mkdir(parents=True, exist_ok=True)
    for name in ("config.yaml", "admin.json"):
        candidate = source / name
        if candidate.is_file():
            shutil.copy2(candidate, data / name)
    credentials = source / "credentials"
    if credentials.is_dir():
        await asyncio.to_thread(
            _copy_tree, credentials, data / "credentials", link=False
        )
    elif credentials.is_file():
        shutil.copy2(credentials, data / "credentials")
    try:
        snapshot = config.load(data / "config.yaml")
    except config.ConfigError as exc:
        reason = "候选预检无法读取当前配置"
        raise UpdateError(reason) from exc
    relative = Path(snapshot.config.apeiria.database)
    if relative.is_absolute() or ".." in relative.parts:
        reason = "候选预检要求数据库路径位于应用目录内"
        raise UpdateError(reason)
    target = worktree / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(_copy_database, root / relative, target)
    plugins = root / "plugins"
    if plugins.is_dir():
        await asyncio.to_thread(_copy_tree, plugins, worktree / "plugins", link=False)
    extensions = Environment(root)
    if extensions.path.is_dir():
        try:
            with extensions.lock():
                await asyncio.to_thread(
                    _copy_tree, extensions.path, worktree / ".apeiria", link=True
                )
        except ExtensionError as exc:
            raise UpdateError(str(exc)) from exc
    return CandidateInputs(
        config_revision=snapshot.revision,
        extension_revision=Environment(worktree).revision(),
    )


def _copy_tree(source: Path, target: Path, *, link: bool) -> None:
    """Copy an isolated runtime tree, optionally reusing file data by hardlink."""
    function = _link_or_copy if link else shutil.copy2
    shutil.copytree(
        source,
        target,
        symlinks=True,
        copy_function=function,
        ignore=shutil.ignore_patterns("environment.lock") if link else None,
    )


def _link_or_copy(source: str, target: str) -> None:
    """Avoid duplicating large read-only extension environments when possible."""
    if Path(source).name in {"pyproject.toml", "uv.lock"}:
        shutil.copy2(source, target)
        return
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def _copy_database(source: Path, target: Path) -> None:
    """Copy a live SQLite database without acquiring the update writer lock."""
    if not source.is_file():
        reason = "候选预检找不到当前数据库"
        raise UpdateError(reason)
    try:
        with (
            sqlite3.connect(
                f"file:{quote(str(source))}?mode=ro", uri=True, timeout=5
            ) as original,
            sqlite3.connect(target) as copy,
        ):
            original.backup(copy)
    except sqlite3.Error as exc:
        reason = "候选预检无法复制当前数据库"
        raise UpdateError(reason) from exc


async def _prepare_extensions(home: Path, venv: Path) -> None:
    """Rebuild a mismatched candidate extension environment in isolation."""
    extensions = Environment(home)
    if not extensions.manifest.is_file():
        return
    shared = shared_versions(environment=venv)
    if extensions.matches(shared):
        return
    logger.info("Candidate extension environment needs synchronization")
    shutil.rmtree(extensions.path / ".venv", ignore_errors=True)
    executable = venv / "bin" / "apeiria"
    if not executable.is_file():
        reason = "候选环境缺少 apeiria 入口，无法同步扩展"
        raise UpdateError(reason)
    result = await run(
        [str(executable), "--cwd", str(home), "ext", "sync"],
        cwd=home,
        output=journal.output,
        capture_stdout=False,
        capture_stderr=False,
        timeout=EXTENSION_SYNC_TIMEOUT,
    )
    if result.returncode:
        reason = "候选扩展环境同步失败，未切换 current；请查看更新日志"
        raise UpdateError(reason)
    if not extensions.matches(shared):
        reason = "候选扩展环境同步后仍与候选应用不一致，未切换 current"
        raise UpdateError(reason)


async def _sync(worktree: Path, venv: Path) -> None:
    """Create the candidate's locked environment without touching the active one."""
    await environment.sync(worktree, venv)


async def _preflight(worktree: Path, venv: Path) -> None:
    """Run the candidate application and require its health endpoint."""
    script = venv / "bin" / "apeiria"
    if not script.is_file():
        reason = "候选环境缺少 apeiria 入口"
        raise UpdateError(reason)
    async with asyncio.timeout(CANDIDATE_TIMEOUT):
        result = await run(
            [str(script), "--cwd", str(worktree), "preflight"],
            cwd=worktree,
            env={"UV_PROJECT_ENVIRONMENT": str(venv), PREFLIGHT_REPORT_ENV: "1"},
            output=journal.output,
            capture_stdout=False,
            capture_stderr=False,
        )
    _check_report(worktree, result.returncode, "候选实例健康检查失败，未停止当前实例")


def _check_report(home: Path, returncode: int, fallback: str) -> None:
    """Require explicit native load evidence from the isolated process."""
    try:
        with (home / PREFLIGHT_REPORT_PATH).open("rb") as report:
            failures = _PLUGIN_FAILURES.validate_json(report.read(_MAX_REPORT))
    except (OSError, ValidationError) as exc:
        reason = fallback if returncode else "候选版本缺少有效的原生插件加载报告"
        raise UpdateError(reason) from exc
    if failures:
        details = "、".join(f"{item.module} ({item.code})" for item in failures)
        reason = f"候选插件加载失败：{details}"
        raise UpdateError(reason)
    if returncode:
        raise UpdateError(fallback)


async def _cleanup(repository: Repository, worktree: Path, temp: Path) -> None:
    """Remove candidate source and environment without touching the active tree."""
    if worktree.exists():
        try:
            await _command(repository, "worktree", "remove", "--force", str(worktree))
        except UpdateError:
            logger.warning("Candidate worktree could not be removed: {}", worktree)
    shutil.rmtree(temp, ignore_errors=True)
    try:
        await _command(repository, "worktree", "prune")
    except UpdateError:
        logger.warning("Candidate worktree metadata could not be pruned")
