"""Replace extension environment mutations for logic-focused tests.

The fake keeps the public ``Environment`` contract (manifest, lock, site-packages
and provenance files) while avoiding a real uv process. Source-specific install
paths still fall back to the real implementation.
"""

import hashlib
import json
import shutil
import sys
import tomllib
from contextlib import suppress
from importlib.metadata import distributions
from pathlib import Path
from zipfile import ZipFile

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from apeiria.extensions import ExtensionError
from apeiria.extensions.environment import project as project_ops
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.types import PackageRef, Source, WheelSource

_ORIGINAL_INSTALL = Environment.install


def patch(monkeypatch) -> None:
    """Install the fake environment methods for one test."""
    monkeypatch.setattr(Environment, "initialize", _initialize)
    monkeypatch.setattr(Environment, "install", _install)
    monkeypatch.setattr(Environment, "uninstall", _uninstall)
    monkeypatch.setattr(Environment, "sync", _sync)
    monkeypatch.setattr(Environment, "reconcile", _reconcile)


async def _initialize(environment: Environment) -> None:
    """Create the files a real initialize would leave behind."""
    environment.path.mkdir(parents=True, exist_ok=True)
    environment.site_packages.mkdir(parents=True, exist_ok=True)
    if not environment.manifest.is_file():
        _write_manifest(environment, ())
    if not environment.lockfile.is_file():
        _write_lock(environment)


async def _install(environment: Environment, source: Source) -> PackageRef:
    """Install a wheel by extracting it; keep other source kinds real."""
    if not isinstance(source, WheelSource):
        return await _ORIGINAL_INSTALL(environment, source)
    wheel = Path(source.path).resolve()
    if wheel.suffix != ".whl" or not wheel.is_file():
        message = "请提供存在的 wheel 文件"
        raise ExtensionError(message)
    name, version = project_ops.wheel_metadata(wheel)
    normalized = canonicalize_name(name)
    with environment.lock():
        environment._prepare_mutation()
        environment.refresh_constraints()
        with ZipFile(wheel) as archive:
            archive.extractall(environment.site_packages)
        info = environment.site_packages / (
            f"{name.replace('-', '_')}-{version or '0'}.dist-info"
        )
        info.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        (info / "direct_url.json").write_text(
            json.dumps({"archive_info": {"hash": f"sha256={digest}"}})
        )
        requirement = f"{name} @ {wheel.as_uri()}"
        dependencies = [
            item
            for item in _dependencies(environment)
            if _requirement_name(item) != normalized
        ]
        dependencies.append(requirement)
        _write_manifest(environment, dependencies)
        _write_lock(environment)
    return PackageRef(
        name=normalized,
        version=version,
        source="archive",
        requirement=requirement,
    )


async def _uninstall(environment: Environment, package: str) -> str:
    """Remove one direct wheel dependency and its installed files."""
    normalized = canonicalize_name(package)
    with environment.lock():
        environment._prepare_mutation()
        dependencies = _dependencies(environment)
        retained = [
            item for item in dependencies if _requirement_name(item) != normalized
        ]
        if len(retained) == len(dependencies):
            message = "只能移除直接声明的发行包"
            raise ExtensionError(message)
        for info in environment.site_packages.glob("*.dist-info"):
            if canonicalize_name(_metadata_name(info)) == normalized:
                _remove_distribution(environment.site_packages, info)
                break
        _write_manifest(environment, retained)
        _write_lock(environment)
    return normalized


async def _sync(environment: Environment) -> None:
    """Keep the fake lock aligned with the extracted distributions."""
    with environment.lock():
        environment._prepare_mutation()
        _write_lock(environment)


async def _reconcile(environment: Environment) -> None:
    """Treat a fake environment as already aligned with the application."""
    if environment.manifest.is_file():
        _write_lock(environment)


def _dependencies(environment: Environment) -> list[str]:
    """Read direct dependency strings from the fake manifest."""
    try:
        data = tomllib.loads(environment.manifest.read_text())
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return []
    values = data.get("project", {}).get("dependencies", [])
    return [value for value in values if isinstance(value, str)]


def _requirement_name(value: str) -> str:
    """Normalize one requirement string for comparison."""
    try:
        return canonicalize_name(Requirement(value).name)
    except InvalidRequirement:
        return ""


def _metadata_name(info: Path) -> str:
    """Read a distribution name from one dist-info directory."""
    try:
        for line in (info / "METADATA").read_text().splitlines():
            key, _, value = line.partition(":")
            if key.lower() == "name":
                return value.strip()
    except OSError, UnicodeError:
        return ""
    return ""


def _remove_distribution(site_packages: Path, info: Path) -> None:
    """Remove files listed by one distribution's RECORD."""
    roots: set[Path] = set()
    try:
        lines = (info / "RECORD").read_text().splitlines()
    except OSError, UnicodeError:
        lines = []
    for line in lines:
        relative = line.partition(",")[0]
        if not relative:
            continue
        path = site_packages / relative
        with suppress(OSError):
            path.unlink()
        if relative.split("/", 1)[0] not in {info.name, ""}:
            roots.add(site_packages / relative.split("/", 1)[0])
    shutil.rmtree(info, ignore_errors=True)
    for root in roots:
        if root.is_dir():
            shutil.rmtree(root, ignore_errors=True)


def _write_manifest(environment: Environment, dependencies: list[str]) -> None:
    """Rewrite the small fake manifest with the current direct dependencies."""
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    constraints = environment._expected_constraints()
    environment.manifest.write_text(
        "[project]\n"
        'name = "apeiria-extensions"\n'
        'version = "0.0.0"\n'
        f'requires-python = "=={python_version}.*"\n'
        f"dependencies = {json.dumps(dependencies)}\n\n"
        "[tool.uv]\n"
        "package = false\n"
        f"constraint-dependencies = {json.dumps(constraints)}\n"
    )


def _write_lock(environment: Environment) -> None:
    """Write a valid lock for every currently extracted distribution."""
    packages = [
        (canonicalize_name(item.metadata["Name"]), item.version)
        for item in distributions(path=[str(environment.site_packages)])
        if item.metadata.get("Name")
    ]
    environment.lockfile.write_text(
        "version = 1\n"
        + "".join(
            f'\n[[package]]\nname = "{name}"\nversion = "{version}"\n'
            for name, version in sorted(packages)
        )
    )
