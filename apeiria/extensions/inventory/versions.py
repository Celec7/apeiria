"""Interpret PyPI candidates without promising dependency compatibility."""

import json
from typing import Literal

from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, Field

from apeiria.extensions.inventory.inventory import Package
from apeiria.extensions.types import ExtensionError

__all__ = ["Release", "Update", "Versions", "available", "parse", "unavailable"]


class Release(BaseModel):
    """Describe a non-yanked release and its published Python constraints."""

    model_config = ConfigDict(frozen=True)
    version: str = Field(min_length=1, max_length=128)
    prerelease: bool
    requires_python: tuple[str, ...] = ()


class Versions(BaseModel):
    """Return ordered candidates from one explicit query, including prereleases."""

    model_config = ConfigDict(frozen=True)
    package: str
    fetched_at: float
    releases: tuple[Release, ...]
    skipped: int = 0


class Update(BaseModel):
    """Distinguish a newer stable candidate from unavailable or failed discovery."""

    model_config = ConfigDict(frozen=True)
    name: str
    current: str | None
    latest: str | None = None
    status: Literal["available", "current", "unavailable", "failed"]
    error: str | None = None


def unavailable(package: Package) -> str | None:
    """Require a direct, installed, explicitly PyPI-backed distribution."""
    if package.requirement is None:
        return "传递依赖由依赖解析器管理"
    if package.version is None:
        return "尚未安装，无法检查已安装版本"
    if package.source != "index":
        return "此安装来源不适用 PyPI 版本检查"
    if package.index != "pypi":
        return "锁文件未确认来自 PyPI，未向公共索引查询"
    return None


def available(package: Package, versions: Versions) -> Update:
    """Suggest only newer stable versions using PEP 440 ordering."""
    try:
        current = Version(package.version or "")
    except InvalidVersion as exc:
        reason = "已安装版本不符合 PEP 440，无法比较更新"
        raise ExtensionError(reason) from exc
    latest = next(
        (item.version for item in versions.releases if not item.prerelease), None
    )
    if latest is None:
        return Update(
            name=package.name,
            current=package.version,
            status="unavailable",
            error="未找到未撤回的稳定版本，可显式查看预发布版本",
        )
    return Update(
        name=package.name,
        current=package.version,
        latest=latest,
        status="available" if Version(latest) > current else "current",
    )


def parse(package: str, content: bytes, fetched_at: float) -> Versions:
    """Read published artifacts, excluding empty or wholly yanked releases."""
    data = json.loads(content)
    releases = data.get("releases") if isinstance(data, dict) else None
    if not isinstance(releases, dict):
        reason = "PyPI 版本列表格式无效"
        raise ExtensionError(reason)
    result = []
    skipped = 0
    for name, files in releases.items():
        try:
            version = Version(name)
        except InvalidVersion:
            skipped += 1
            continue
        if not isinstance(files, list) or any(
            not isinstance(item, dict) for item in files
        ):
            reason = "PyPI 发行文件格式无效"
            raise ExtensionError(reason)
        usable = [item for item in files if not item.get("yanked", False)]
        if not usable:
            continue
        constraints = sorted(
            {
                item["requires_python"]
                for item in usable
                if isinstance(item.get("requires_python"), str)
            }
        )
        result.append(
            (
                version,
                Release(
                    version=name,
                    prerelease=version.is_prerelease,
                    requires_python=tuple(constraints),
                ),
            )
        )
    return Versions(
        package=package,
        fetched_at=fetched_at,
        releases=tuple(
            item for _, item in sorted(result, key=lambda item: item[0], reverse=True)
        ),
        skipped=skipped,
    )
