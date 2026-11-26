"""Read source-aware update candidates without mutating the extension project."""

import asyncio
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.catalog import Catalog
from apeiria.extensions.inventory.inventory import Package, packages
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.types import ExtensionError, UpdateView

__all__ = ["check_updates"]


async def check_updates(
    root: Path,
    *,
    catalog: Catalog | None = None,
) -> tuple[UpdateView, ...]:
    """Check direct installed packages against PyPI or their GitHub source.

    Args:
        root: Application directory owning the extension project.
        catalog: Optional owned PyPI client for deterministic tests.
    """
    environment = Environment(root)
    installed = packages(environment)
    store = catalog or Catalog(root)
    try:
        result = []
        for package in installed:
            if package.requirement is None:
                continue
            if package.source == "index":
                result.append(await _pypi_update(package, store))
            elif package.source == "git":
                result.append(await _github_update(root, package))
            else:
                result.append(
                    UpdateView(
                        package=package.name,
                        source="local",
                        status="unavailable",
                        current_version=package.version,
                        reason="此安装来源不支持自动更新检查",
                    )
                )
        return tuple(result)
    finally:
        if catalog is None:
            await store.close()


async def _pypi_update(package: Package, catalog: Catalog) -> UpdateView:  # noqa: PLR0911
    """Compare one direct index package with stable PyPI releases."""
    if package.index != "pypi":
        return UpdateView(
            package=package.name,
            source="pypi",
            status="unavailable",
            current_version=package.version,
            reason="锁文件未确认来自 PyPI，未向公共索引查询",
        )
    try:
        current = Version(package.version or "")
        requirement = Requirement(package.requirement or "")
    except InvalidVersion, InvalidRequirement:
        return UpdateView(
            package=package.name,
            source="pypi",
            status="failed",
            current_version=package.version,
            reason="已安装版本或版本约束无效",
        )
    try:
        versions = await catalog.versions(package)
    except ExtensionError as exc:
        return UpdateView(
            package=package.name,
            source="pypi",
            status="failed",
            current_version=package.version,
            reason=str(exc),
        )
    candidates = [
        release
        for release in versions.releases
        if not release.prerelease
        and _python_compatible(release.requires_python)
        and _parse_version(release.version) > current
    ]
    if _exact_requirement(requirement.specifier):
        return UpdateView(
            package=package.name,
            source="pypi",
            status="pinned",
            current_version=package.version,
            reason="当前版本约束固定了精确版本",
        )
    if not candidates:
        return UpdateView(
            package=package.name,
            source="pypi",
            status="current",
            current_version=package.version,
        )
    candidate = max(candidates, key=lambda release: _parse_version(release.version))
    if not requirement.specifier.contains(candidate.version, prereleases=True):
        return UpdateView(
            package=package.name,
            source="pypi",
            status="blocked",
            current_version=package.version,
            candidate_version=candidate.version,
            reason="有更新版本，但当前版本约束不允许",
        )
    return UpdateView(
        package=package.name,
        source="pypi",
        status="available",
        current_version=package.version,
        candidate_version=candidate.version,
    )


async def _github_update(root: Path, package: Package) -> UpdateView:  # noqa: PLR0911
    """Compare one Git source with its current branch, tag or HEAD."""
    source = _git_source(root, package.name)
    if source is None:
        return UpdateView(
            package=package.name,
            source="github",
            status="unavailable",
            current_version=package.version,
            reason="未找到 GitHub 来源记录",
        )
    url, revision = source
    locked = _locked_commit(root, package.name)
    if locked is None:
        return UpdateView(
            package=package.name,
            source="github",
            status="unavailable",
            current_version=package.version,
            reason="锁文件未记录 Git 提交",
        )
    if revision is not None and re.fullmatch(r"[0-9a-fA-F]{7,64}", revision):
        return UpdateView(
            package=package.name,
            source="github",
            status="pinned",
            current_version=package.version,
            current_revision=locked,
            reason="当前来源固定在提交",
        )
    try:
        candidate = await asyncio.to_thread(_remote_commit, url, revision)
    except (OSError, subprocess.SubprocessError, ExtensionError) as exc:
        return UpdateView(
            package=package.name,
            source="github",
            status="failed",
            current_version=package.version,
            current_revision=locked,
            reason=str(exc) or "GitHub 来源检查失败",
        )
    if candidate is None:
        return UpdateView(
            package=package.name,
            source="github",
            status="failed",
            current_version=package.version,
            current_revision=locked,
            reason="无法解析 GitHub 来源引用",
        )
    if candidate == locked:
        return UpdateView(
            package=package.name,
            source="github",
            status="current",
            current_version=package.version,
            current_revision=locked,
            candidate_revision=candidate,
        )
    return UpdateView(
        package=package.name,
        source="github",
        status="available",
        current_version=package.version,
        current_revision=locked,
        candidate_revision=candidate,
    )


def _git_source(root: Path, name: str) -> tuple[str, str | None] | None:
    """Read the declared Git URL and revision for one direct package."""
    try:
        manifest = tomllib.loads(
            (root / ".apeiria/pyproject.toml").read_text(encoding="utf-8")
        )
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return None
    sources = manifest.get("tool", {}).get("uv", {}).get("sources", {})
    for package, source in sources.items():
        if canonical_name(package) != canonical_name(name) or not isinstance(
            source, dict
        ):
            continue
        url = source.get("git")
        revision = source.get("rev")
        if isinstance(url, str):
            return url, revision if isinstance(revision, str) else None
    return None


def _locked_commit(root: Path, name: str) -> str | None:
    """Read the commit recorded for one package in the uv lock."""
    try:
        data = tomllib.loads((root / ".apeiria/uv.lock").read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return None
    for package in data.get("package", []):
        if not isinstance(package, dict) or canonical_name(
            str(package.get("name", ""))
        ) != canonical_name(name):
            continue
        source = package.get("source", {})
        value = source.get("git") if isinstance(source, dict) else None
        if isinstance(value, str) and "#" in value:
            return value.rsplit("#", 1)[1]
    return None


def _remote_commit(url: str, revision: str | None) -> str | None:
    """Resolve one Git ref or HEAD without cloning or prompting for credentials."""
    arguments = ["git", "ls-remote", url]
    if revision is None:
        arguments.append("HEAD")
        refs = ("HEAD",)
    else:
        refs = (
            f"refs/heads/{revision}",
            f"refs/tags/{revision}^{{}}",
            f"refs/tags/{revision}",
        )
        arguments.extend(refs)
    environment = os.environ.copy()
    environment["GIT_TERMINAL_PROMPT"] = "0"
    try:
        completed = subprocess.run(
            arguments,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
            env=environment,
        )
    except subprocess.TimeoutExpired as exc:
        message = "GitHub 来源检查超时"
        raise ExtensionError(message) from exc
    if completed.returncode:
        message = completed.stderr.strip() or "GitHub 来源检查失败"
        raise ExtensionError(message)
    matches = {}
    for line in completed.stdout.splitlines():
        commit, _, ref = line.partition("\t")
        if ref:
            matches[ref] = commit
    for ref in refs:
        if ref in matches:
            return matches[ref]
    return None


def _python_compatible(constraints: tuple[str, ...]) -> bool:
    """Return whether one release supports the running Python version."""
    if not constraints:
        return True
    current = Version(f"{sys.version_info.major}.{sys.version_info.minor}")
    for constraint in constraints:
        try:
            if SpecifierSet(constraint).contains(current):
                return True
        except InvalidSpecifier:
            continue
    return False


def _parse_version(value: str) -> Version:
    """Parse a release version while letting invalid data fail the check."""
    try:
        return Version(value)
    except InvalidVersion as exc:
        message = "版本列表包含无效版本"
        raise ExtensionError(message) from exc


def _exact_requirement(specifier: SpecifierSet) -> bool:
    """Return whether a requirement pins one exact version."""
    return any(
        item.operator in {"==", "==="} and "*" not in item.version for item in specifier
    )
