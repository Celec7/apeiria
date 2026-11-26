"""Read extension project health from local files and installed metadata."""

import tomllib
from importlib.metadata import distributions
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement

from apeiria.extensions.environment.distributions import shared_versions
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.types import EnvironmentProblem, EnvironmentStatus

__all__ = ["environment_status"]


def environment_status(root: Path) -> EnvironmentStatus:
    """Read extension project health from local files and installed metadata.

    Args:
        root: Application directory owning the extension project.
    """
    environment = Environment(root)
    initialized = (
        environment.manifest.is_file()
        and environment.lockfile.is_file()
        and environment.site_packages.is_dir()
    )
    manifest_valid = _valid_toml(environment.manifest)
    lock_valid = _valid_toml(environment.lockfile)
    venv_present = environment.site_packages.is_dir()
    problems: list[EnvironmentProblem] = []
    if not initialized:
        problems.append(
            EnvironmentProblem(
                code="not-initialized",
                message="扩展环境未准备，请先初始化独立环境",
            )
        )
    if environment.manifest.is_file() and not manifest_valid:
        problems.append(
            EnvironmentProblem(
                code="invalid-manifest",
                message="扩展项目清单无效，请检查 pyproject.toml",
            )
        )
    if environment.lockfile.is_file() and not lock_valid:
        problems.append(
            EnvironmentProblem(
                code="invalid-lock",
                message="扩展锁文件无效，请检查 uv.lock",
            )
        )
    if manifest_valid and lock_valid and not venv_present:
        problems.append(
            EnvironmentProblem(
                code="missing-venv",
                message="扩展虚拟环境不存在，请重新同步环境",
            )
        )
    drift: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    locked, missing = _locked_packages(environment.lockfile) if lock_valid else ({}, ())
    if missing:
        problems.append(
            EnvironmentProblem(
                code="missing-archive",
                message=f"缺少扩展归档（{'、'.join(missing)}），请恢复原归档或重新复制安装",
            )
        )
    if manifest_valid and lock_valid and venv_present:
        installed = _installed_packages(environment.site_packages)
        direct = _direct_names(environment.manifest)
        changed = {
            name
            for name in direct
            if name not in installed or installed[name] != locked.get(name)
        }
        changed.update(
            name for name, version in installed.items() if locked.get(name) != version
        )
        drift = tuple(sorted(changed))
        if drift:
            problems.append(
                EnvironmentProblem(
                    code="lock-drift",
                    message="当前环境与锁文件不一致，请重新同步或检查环境",
                )
            )
        conflicts = _shared_conflicts(environment)
        if conflicts:
            problems.append(
                EnvironmentProblem(
                    code="shared-conflict",
                    message="扩展共享依赖与应用版本不一致",
                )
            )
    return EnvironmentStatus(
        initialized=initialized,
        healthy=not problems,
        manifest_valid=manifest_valid,
        lock_valid=lock_valid,
        venv_present=venv_present,
        lock_drift=bool(drift),
        shared_conflicts=conflicts,
        problems=tuple(problems),
    )


def _valid_toml(path: Path) -> bool:
    """Return whether one file contains valid UTF-8 TOML."""
    if not path.is_file():
        return False
    try:
        tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return False
    return True


def _direct_names(path: Path) -> set[str]:
    """Read normalized direct dependency names from the project manifest."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return set()
    names = set()
    for text in data.get("project", {}).get("dependencies", []):
        if not isinstance(text, str):
            continue
        try:
            names.add(canonical_name(Requirement(text).name))
        except InvalidRequirement:
            continue
    return names


def _locked_packages(path: Path) -> tuple[dict[str, str], tuple[str, ...]]:
    """Read locked versions and report packages whose local wheels are absent."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return {}, ()
    versions: dict[str, str] = {}
    missing: set[str] = set()
    for item in data.get("package", []):
        if not isinstance(item, dict):
            continue
        name, version = item.get("name"), item.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        normalized = canonical_name(name)
        versions[normalized] = version
        source = item.get("source")
        archive = source.get("path") if isinstance(source, dict) else None
        if (
            isinstance(archive, str)
            and Path(archive).suffix == ".whl"
            and not (path.parent / archive).is_file()
        ):
            missing.add(normalized)
    return versions, tuple(sorted(missing))


def _installed_packages(path: Path) -> dict[str, str]:
    """Read normalized package versions from one site-packages directory."""
    result = {}
    for distribution in distributions(path=[str(path)]):
        name = distribution.metadata.get("Name")
        if not name:
            continue
        try:
            result[canonical_name(name)] = distribution.version
        except AttributeError, ValueError:
            continue
    return result


def _shared_conflicts(environment: Environment) -> tuple[str, ...]:
    """Compare extension copies of application-shared packages."""
    application = shared_versions()
    installed = _installed_packages(environment.site_packages)
    return tuple(
        sorted(
            f"{name}: app {version} != extension {installed[name]}"
            for name, version in application.items()
            if name in installed and installed[name] != version
        )
    )
