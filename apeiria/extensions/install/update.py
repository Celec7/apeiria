"""Coordinate updates, exact version switches and requirement edits."""

from collections.abc import Awaitable, Callable
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement

from apeiria.extensions.activation import entries
from apeiria.extensions.environment.distributions import find_distribution
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.install.mutations import Mutations
from apeiria.extensions.inventory.inventory import packages
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.types import (
    EntryCandidate,
    ExtensionError,
    MutationResult,
    PackageRef,
    Source,
    StageResult,
    UpdateResult,
)

__all__ = [
    "follow",
    "set_requirement",
    "set_revision",
    "set_source",
    "set_version",
    "update",
]


async def update(
    root: Path,
    package: str,
    *,
    mutations: Mutations | None = None,
) -> UpdateResult:
    """Upgrade one direct package within its current source and constraints."""
    return await _mutate(
        root,
        package,
        lambda environment, name: environment.update(name),
        mutations=mutations,
    )


async def set_version(
    root: Path,
    package: str,
    version: str,
    *,
    mutations: Mutations | None = None,
) -> UpdateResult:
    """Pin one direct index package to an exact version."""
    return await _mutate(
        root,
        package,
        lambda environment, name: environment.set_version(name, version),
        mutations=mutations,
    )


async def follow(
    root: Path,
    package: str,
    *,
    mutations: Mutations | None = None,
) -> UpdateResult:
    """Remove every version constraint from one direct package."""
    return await _mutate(
        root,
        package,
        lambda environment, name: environment.follow(name),
        mutations=mutations,
    )


async def set_requirement(
    root: Path,
    package: str,
    *,
    specifier: str | None = None,
    extras: tuple[str, ...] | None = None,
    mutations: Mutations | None = None,
) -> UpdateResult:
    """Edit one direct index requirement while preserving omitted fields."""
    return await _mutate(
        root,
        package,
        lambda environment, name: environment.set_requirement(
            name,
            specifier=specifier,
            extras=extras,
        ),
        mutations=mutations,
    )


async def set_source(
    root: Path,
    package: str,
    source: Source,
    *,
    mutations: Mutations | None = None,
) -> UpdateResult:
    """Replace one direct package source while preserving its loading policy."""
    return await _mutate(
        root,
        package,
        lambda environment, name: environment.set_source(name, source),
        mutations=mutations,
    )


async def set_revision(
    root: Path,
    package: str,
    revision: str,
    *,
    mutations: Mutations | None = None,
) -> UpdateResult:
    """Switch one Git source to another branch, tag or commit."""
    return await _mutate(
        root,
        package,
        lambda environment, name: environment.set_revision(name, revision),
        mutations=mutations,
    )


async def _mutate(
    root: Path,
    package: str,
    operation: Callable[[Environment, str], Awaitable[None]],
    *,
    mutations: Mutations | None,
) -> UpdateResult:
    """Run one direct-package mutation and return the current package facts."""
    gate = mutations or Mutations()
    name = canonical_name(package)
    async with gate.enter():
        environment = Environment(root)
        before = find_distribution(environment.site_packages, name)
        previous_version = before.version if before is not None else None
        await operation(environment, name)
        current = _package_ref(root, name)
        stages = MutationResult(
            environment=StageResult(status="succeeded"),
            entries=StageResult(status="skipped"),
            config=StageResult(status="skipped"),
        )
        try:
            found = entries.candidates(root, name)
        except (ExtensionError, OSError) as exc:
            stages = stages.model_copy(
                update={"entries": StageResult(status="failed", message=str(exc))}
            )
            found = ()
        return UpdateResult(
            package=current,
            previous_version=previous_version,
            new_entries=_new_entries(root, found),
            restart_required=True,
            stages=stages,
        )


def _package_ref(root: Path, name: str) -> PackageRef:
    """Read one package row after a mutation without exposing inventory internals."""
    for package in packages(Environment(root)):
        if canonical_name(package.name) == canonical_name(name):
            return PackageRef(
                name=package.name,
                version=package.version,
                source=package.source,
                requirement=package.requirement,
                extras=_extras(package.requirement),
            )
    message = "发行包未安装"
    raise ExtensionError(message)


def _new_entries(
    root: Path, found: tuple[EntryCandidate, ...]
) -> tuple[EntryCandidate, ...]:
    """Return only candidates that are not already registered."""
    from apeiria import config

    try:
        settings = config.load(root / "data/config.yaml").config
    except config.ConfigError:
        return found
    registered = config.extension_modules(settings)
    return tuple(item for item in found if item.module not in registered)


def _extras(requirement: str | None) -> tuple[str, ...]:
    """Read canonical extras from one requirement without failing the update."""
    if requirement is None:
        return ()
    try:
        parsed = Requirement(requirement)
    except InvalidRequirement:
        return ()
    return tuple(sorted(canonical_name(extra) for extra in parsed.extras))
