"""Read installed distributions independently of native module loading."""

import json
import re
import tomllib
from importlib.metadata import Distribution, distributions
from typing import Literal

from pydantic import BaseModel, ConfigDict

from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.modules import extension_entries
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.types import BusyError, ExtensionError, PackageSource

__all__ = [
    "Package",
    "UnmanagedExtension",
    "package_inventory",
    "packages",
]


class Package(BaseModel):
    """Describe an installed or declared distribution without guessing import names."""

    model_config = ConfigDict(frozen=True)
    name: str
    version: str | None
    requirement: str | None = None
    source: PackageSource
    location: str | None = None
    revision: str | None = None
    index: Literal["pypi", "other"] | None = None
    locked: bool = False


class UnmanagedExtension(BaseModel):
    """Describe one statically identified entry in an unrecorded package."""

    model_config = ConfigDict(frozen=True)
    package: str
    version: str
    kind: Literal["plugin", "adapter"]
    module: str


def packages(environment: Environment) -> tuple[Package, ...]:
    """List direct and transitive packages under the environment's writer lock.

    Missing direct dependencies remain visible with no installed version.
    Reading an uninitialized application never creates an extension directory.
    """
    if not environment.manifest.exists():
        return ()
    with environment.lock():
        return _packages_locked(
            environment,
            tuple(distributions(path=[str(environment.site_packages)])),
        )


def package_inventory(
    environment: Environment,
) -> tuple[tuple[Package, ...], tuple[UnmanagedExtension, ...]]:
    """Read package rows and unrecorded entries from one metadata snapshot."""
    if not environment.manifest.exists():
        return (), ()
    try:
        with environment.lock():
            installed = tuple(distributions(path=[str(environment.site_packages)]))
            package_rows = _packages_locked(environment, installed)
            candidates = (
                _unmanaged_extensions_locked(environment, installed)
                if environment.manifest.is_file()
                and environment.lockfile.is_file()
                and environment.site_packages.is_dir()
                else ()
            )
    except BusyError, OSError, ValueError, TypeError, KeyError, AttributeError:
        raise ExtensionError("无法读取扩展环境清单，请检查独立环境") from None
    return package_rows, candidates


def _packages_locked(
    environment: Environment, installed_distributions: tuple[Distribution, ...]
) -> tuple[Package, ...]:
    """Build package rows from one already enumerated distribution snapshot."""
    try:
        project = tomllib.loads(environment.manifest.read_text())
        origins = _indexes(environment)
        locked = _locked_names(environment)
        requirements = {}
        for requirement in project.get("project", {}).get("dependencies", []):
            match = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement)
            if match is None:
                raise ValueError  # noqa: TRY301
            requirements[_name(match[0])] = requirement
        installed = {}
        for distribution in installed_distributions:
            name = _name(distribution.metadata["Name"])
            origin = json.loads(distribution.read_text("direct_url.json") or "{}")
            installed[name] = Package.model_validate(
                {
                    "name": name,
                    "version": distribution.version,
                    "requirement": requirements.get(name),
                    "source": _source(origin),
                    "index": origins.get((name, distribution.version)),
                    "location": origin.get("url"),
                    "revision": origin.get("vcs_info", {}).get("commit_id"),
                    "locked": name in locked,
                }
            )
        for name, requirement in requirements.items():
            if name not in installed:
                installed[name] = Package(
                    name=name,
                    version=None,
                    requirement=requirement,
                    source="unknown",
                    locked=name in locked,
                )
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        reason = "扩展清单或已安装包元数据无效，请检查独立环境"
        raise ExtensionError(reason) from exc
    return tuple(installed[name] for name in sorted(installed))


def _unmanaged_extensions_locked(
    environment: Environment,
    installed_distributions: tuple[Distribution, ...],
) -> tuple[UnmanagedExtension, ...]:
    """Read unique extension candidates while holding the environment lock."""
    expected = _declared_names(environment)
    candidates: dict[str, list[UnmanagedExtension]] = {}
    counts: dict[str, int] = {}
    for distribution in installed_distributions:
        raw_name = distribution.metadata.get("Name")
        if not raw_name or (name := _name(raw_name)) in expected:
            continue
        counts[name] = counts.get(name, 0) + 1
        candidates.setdefault(name, []).extend(
            _distribution_extensions(distribution, raw_name)
        )
    return tuple(
        sorted(
            (
                item
                for name, entries in candidates.items()
                if counts[name] == 1
                for item in entries
            ),
            key=lambda item: (item.package.lower(), item.kind, item.module),
        )
    )


def _declared_names(environment: Environment) -> set[str]:
    """Return direct and locked package identities for unmanaged discovery."""
    project = tomllib.loads(environment.manifest.read_text())
    direct = set()
    for requirement in project.get("project", {}).get("dependencies", []):
        match = (
            re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement)
            if isinstance(requirement, str)
            else None
        )
        if match is None:
            raise ValueError
        direct.add(_name(match[0]))
    return direct | _locked_names(environment)


def _distribution_extensions(
    distribution: Distribution, name: str
) -> list[UnmanagedExtension]:
    """Describe static entries from one uniquely named distribution."""
    try:
        version = distribution.version
    except AttributeError, ValueError:
        return []
    return [
        UnmanagedExtension(
            package=name,
            version=version,
            kind=kind,
            module=module,
        )
        for kind, module in extension_entries(distribution)
    ]


def _name(value: str) -> str:
    """Normalize distribution names using the Python package index convention."""
    return canonical_name(value)


def _indexes(environment: Environment) -> dict[tuple[str, str], str]:
    """Classify locked registries without exposing private URLs or credentials."""
    try:
        locked = tomllib.loads(environment.lockfile.read_text())
    except FileNotFoundError:
        return {}
    result = {}
    for item in locked.get("package", []):
        registry = item.get("source", {}).get("registry")
        if isinstance(registry, str):
            key = (_name(item["name"]), item["version"])
            value = (
                "pypi" if registry.rstrip("/") == "https://pypi.org/simple" else "other"
            )
            result[key] = (
                value if key not in result or result[key] == value else "other"
            )
    return result


def _locked_names(environment: Environment) -> set[str]:
    """Return normalized distribution names recorded in the uv lockfile."""
    try:
        locked = tomllib.loads(environment.lockfile.read_text())
    except FileNotFoundError:
        return set()
    return {
        _name(item["name"])
        for item in locked.get("package", [])
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def _source(origin: dict) -> PackageSource:
    """Classify installed provenance from standard direct-url metadata."""
    if origin.get("vcs_info"):
        return "git"
    if origin.get("dir_info", {}).get("editable"):
        return "editable"
    if origin.get("archive_info") is not None:
        return "archive"
    return "local" if origin.get("url") else "index"
