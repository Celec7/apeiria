"""Own reusable uv project operations for the extension environment."""

import asyncio
import json
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from apeiria import journal
from apeiria.extensions.environment.distributions import shared_versions
from apeiria.extensions.types import ExtensionError
from apeiria.process import run

if TYPE_CHECKING:
    from apeiria.extensions.environment.environment import Environment

__all__ = [
    "build_wheel",
    "check_shared",
    "dry_run",
    "git_package",
    "uv",
    "verify",
    "wheel_metadata",
]


async def uv(
    environment: Environment,
    project: Path,
    arguments: list[str],
    descriptor: int,
    *,
    capture_stdout: bool = False,
) -> tuple[str, str]:
    """Run bounded uv work while retaining the environment writer lock."""
    executable = shutil.which("uv")
    if executable is None:
        message = "找不到 uv，请先安装 uv 并加入 PATH"
        raise ExtensionError(message)
    async with asyncio.timeout(300):
        result = await run(
            [
                executable,
                *arguments,
                "--project",
                str(project),
                "--python",
                sys.executable,
            ],
            cwd=environment.root,
            env={"UV_PROJECT_ENVIRONMENT": str(environment.path / ".venv")},
            pass_fds=(descriptor,),
            output=journal.output,
            capture_stdout=capture_stdout,
        )
    if result.returncode:
        raise ExtensionError(result.stderr)
    return result.stdout, result.stderr


async def build_wheel(source: Path, destination: Path) -> Path:
    """Build one local project into a wheel without touching the source tree."""
    executable = shutil.which("uv")
    if executable is None:
        message = "找不到 uv，请先安装 uv 并加入 PATH"
        raise ExtensionError(message)
    async with asyncio.timeout(300):
        result = await run(
            [
                executable,
                "build",
                str(source),
                "--wheel",
                "--out-dir",
                str(destination),
                "--python",
                sys.executable,
            ],
            cwd=source.parent,
            output=journal.output,
            capture_stdout=False,
        )
    if result.returncode:
        raise ExtensionError(result.stderr)
    wheels = tuple(destination.glob("*.whl"))
    if len(wheels) != 1:
        message = "本地项目未生成唯一 wheel"
        raise ExtensionError(message)
    return wheels[0]


def git_package(project: Path, target: str) -> str:
    """Find a resolved distribution name without guessing it from a repository."""
    url = target.partition("@")[0].removeprefix("git+")
    try:
        manifest = tomllib.loads(
            (project / "pyproject.toml").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        message = "无法读取扩展项目清单"
        raise ExtensionError(message) from exc
    names = [
        name
        for name, source in manifest.get("tool", {})
        .get("uv", {})
        .get("sources", {})
        .items()
        if isinstance(source, dict)
        and isinstance(source.get("git"), str)
        and source["git"].removesuffix(".git").lower()
        == url.removesuffix(".git").lower()
    ]
    if len(names) != 1:
        message = "无法从解析结果确认 GitHub 发行包名称，请检查仓库配置"
        raise ExtensionError(message)
    return names[0]


async def dry_run(
    environment: Environment, project: Path, descriptor: int
) -> list[dict[str, str]]:
    """Return uv's actual target-environment changes for one locked project."""
    output, _ = await uv(
        environment,
        project,
        ["sync", "--locked", "--dry-run", "--output-format", "json"],
        descriptor,
        capture_stdout=True,
    )
    try:
        result = json.loads(output)
        changes = result["sync"]["changes"]
    except (ValueError, KeyError, TypeError) as exc:
        message = "uv 未返回可识别的环境变更预览，请检查 uv 版本"
        raise ExtensionError(message) from exc
    if result.get("dry_run") is not True or not isinstance(changes, list):
        message = "uv 未返回有效的 dry-run 结果"
        raise ExtensionError(message)
    return changes


async def verify(environment: Environment, descriptor: int) -> None:
    """Require a locked dry run to find no remaining installation changes."""
    if await dry_run(environment, environment.path, descriptor):
        message = "环境尚未与锁文件同步，不能确认操作完成"
        raise ExtensionError(message)


def check_shared(project: Path, *, shared: dict[str, str] | None = None) -> None:
    """Reject locked shared libraries that conflict with the application."""
    shared = shared_versions() if shared is None else shared
    try:
        content = (project / "uv.lock").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        message = "无法读取扩展锁文件"
        raise ExtensionError(message) from exc
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError as exc:
        message = "扩展锁文件无效"
        raise ExtensionError(message) from exc
    for package in data.get("package", []):
        name = package["name"]
        if name in shared and shared[name] != package.get("version"):
            message = f"扩展锁文件中的 {name} 与应用版本冲突，请先核对共享依赖约束"
            raise ExtensionError(message)


def wheel_metadata(path: Path) -> tuple[str, str | None]:
    """Read a wheel's distribution name and version without installing it."""
    try:
        with zipfile.ZipFile(path) as archive:
            metadata = next(
                name
                for name in archive.namelist()
                if name.endswith(".dist-info/METADATA")
            )
            name = None
            version = None
            for line in archive.read(metadata).decode("utf-8").splitlines():
                key, _, value = line.partition(":")
                if key.lower() == "name":
                    name = value.strip()
                elif key.lower() == "version":
                    version = value.strip()
            if name is None:
                message = "wheel 缺少发行包名称"
                raise ExtensionError(message)
            return name, version
    except (OSError, UnicodeError, StopIteration, zipfile.BadZipFile) as exc:
        message = "无法读取本地 wheel 元数据"
        raise ExtensionError(message) from exc
