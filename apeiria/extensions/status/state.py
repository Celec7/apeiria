"""Aggregate environment, package, entry and runtime facts for management readers."""

from pathlib import Path
from typing import Literal

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from apeiria import config
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.availability import available_modules
from apeiria.extensions.inventory.inventory import package_inventory
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.runtime.state import runtime_state
from apeiria.extensions.status.environment import environment_status
from apeiria.extensions.types import (
    EntryRef,
    ExtensionError,
    ExtensionState,
    PackageView,
)

__all__ = ["extension_state"]


def extension_state(root: Path) -> ExtensionState:
    """Aggregate environment, package, entry and runtime facts for readers.

    Args:
        root: Application directory owning the extension project.
    """
    environment = environment_status(root)
    inventory_error = None
    try:
        package_rows, _ = package_inventory(Environment(root))
    except (ExtensionError, OSError) as exc:
        package_rows = ()
        inventory_error = str(exc) or "无法读取扩展环境清单，请检查独立环境"
    settings = None
    config_error = None
    try:
        settings = config.load(root / "data/config.yaml").config
    except config.ConfigError as exc:
        config_error = str(exc)
    entries, kinds = _configured_entries(root, settings)
    runtime = runtime_state(kinds)
    views = []
    for package in package_rows:
        owner = canonical_name(package.name)
        views.append(
            PackageView(
                name=package.name,
                version=package.version,
                source=package.source,
                requirement=package.requirement,
                extras=_extras(package.requirement),
                entries=entries.get(owner, ()),
            )
        )
    return ExtensionState(
        environment=environment,
        packages=tuple(views),
        runtime=runtime,
        inventory_error=inventory_error,
        config_error=config_error,
    )


def _configured_entries(
    root: Path, settings: config.Config | None
) -> tuple[
    dict[str, tuple[EntryRef, ...]],
    dict[str, Literal["plugin", "adapter"]],
]:
    """Read grouped entries and native kinds."""
    if settings is None:
        return {}, {}
    records: dict[str, list[EntryRef]] = {}
    kinds: dict[str, Literal["plugin", "adapter"]] = {}
    modules = set(config.extension_modules(settings))
    try:
        present = available_modules(root, modules)
    except ExtensionError:
        present = frozenset()
    for kind, section in (("plugin", "plugins"), ("adapter", "adapters")):
        records_for_section = config.extension_records(settings, section)
        for module, (owner, entry) in records_for_section.items():
            kinds[module] = kind
            if owner is None or owner.startswith("@"):
                continue
            records.setdefault(canonicalize_name(owner), []).append(
                EntryRef(
                    kind=kind,
                    module=module,
                    enabled=entry.load == "enabled",
                    available=module in present,
                    load=entry.load,
                )
            )
    return (
        {
            owner: tuple(sorted(values, key=lambda item: (item.kind, item.module)))
            for owner, values in records.items()
        },
        kinds,
    )


def _extras(requirement: str | None) -> tuple[str, ...]:
    """Read canonical extras without treating a malformed requirement as fatal."""
    if requirement is None:
        return ()
    try:
        parsed = Requirement(requirement)
    except InvalidRequirement:
        return ()
    return tuple(sorted(canonicalize_name(extra) for extra in parsed.extras))
