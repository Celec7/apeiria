"""Project installed extensions into the user-facing plugin and Adapter model."""

from collections.abc import Iterable
from importlib.metadata import Distribution, distributions
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from apeiria import config
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.environment.extras import feature_extras
from apeiria.extensions.inventory.dependencies import dependency_owners
from apeiria.extensions.inventory.modules import extension_entries, owns_module
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.status.state import extension_state
from apeiria.extensions.types import (
    ConfigTarget,
    ExtensionVariant,
    ExtensionView,
    ExtrasView,
    Kind,
    PackageView,
)
from apeiria.plugins import BUILTINS

if TYPE_CHECKING:
    from apeiria.extension_entries import Entry

__all__ = ["extension_views"]

RuntimeStatus = Literal["not_attempted", "loading", "loaded", "failed"]
Section = Literal["plugins", "adapters"]


def extension_views(root: Path, kind: Kind) -> tuple[ExtensionView, ...]:
    """Return installed extensions plus read-only application-provided entries.

    Args:
        root: Application directory owning the extension project.
        kind: User-facing extension category.
    """
    state = extension_state(root)
    environment = Environment(root)
    installed = _installed(path=environment.site_packages)
    application = _installed()
    runtime: dict[str, RuntimeStatus] = {
        item.module: item.state for item in state.runtime.entries
    }
    section: Section = "plugins" if kind == "plugin" else "adapters"
    metadata = _plugin_metadata()
    managed = {
        canonical_name(package.name)
        for package in state.packages
        if package.requirement is not None and package.version is not None
    }
    environment_dependencies = dependency_owners(installed.values())
    application_dependencies = dependency_owners(application.values())
    views = _extension_views(
        state.packages, installed, runtime, kind, section, metadata
    )
    seen = {canonical_name(item.id) for item in views}
    views += _application_views(
        root,
        {**installed, **application},
        runtime,
        kind,
        section,
        seen,
        application_dependencies,
        environment_dependencies,
        metadata,
    )
    seen.update(canonical_name(item.id) for item in views)
    views += _dependency_views(
        installed,
        application,
        managed,
        environment_dependencies,
        application_dependencies,
        runtime,
        kind,
        section,
        seen,
        metadata,
    )
    if kind == "plugin":
        views += _builtin_views(root, runtime, metadata)
    return tuple(sorted(views, key=lambda item: item.name.casefold()))


def _extension_views(
    packages: tuple[PackageView, ...],
    installed: dict[str, Distribution],
    runtime: dict[str, RuntimeStatus],
    kind: Kind,
    section: Section,
    metadata: dict[str, tuple[str, str]],
) -> list[ExtensionView]:
    """Project direct packages from the isolated extension environment."""
    views = []
    for package in packages:
        if package.requirement is None:
            continue
        entries = tuple(item for item in package.entries if item.kind == kind)
        if not entries:
            continue
        distribution = installed.get(canonical_name(package.name))
        identity = _variant_identities((item.module for item in entries), metadata)
        variants = tuple(
            ExtensionVariant(
                id=item.module,
                label=_variant_label(item.module),
                enabled=item.enabled,
                runtime=runtime.get(item.module, "not_attempted"),
                config=ConfigTarget(
                    section=section, module=item.module, package=package.name
                ),
                name=identity[item.module][0],
                description=identity[item.module][1],
            )
            for item in entries
        )
        name, description = _view_identity(
            package.name,
            tuple(item.module for item in entries),
            identity,
            _description(distribution),
        )
        views.append(
            ExtensionView(
                id=package.name,
                kind=kind,
                origin="extension",
                name=name,
                description=description,
                version=package.version,
                enabled=any(item.enabled for item in entries),
                runtime=_runtime(variants),
                variants=variants,
                extras=ExtrasView(
                    available=_available_extras(distribution),
                    selected=package.extras,
                    editable=package.source == "index",
                ),
                config=variants[0].config if variants else None,
                package_actions=("update", "uninstall", "extras"),
                entry_actions=("enable", "disable", "configure"),
            )
        )
    return views


def _application_views(  # noqa: PLR0913, PLR0917 - explicit read-model inputs.
    root: Path,
    installed: dict[str, Distribution],
    runtime: dict[str, RuntimeStatus],
    kind: Kind,
    section: Section,
    seen: set[str],
    dependencies: dict[str, tuple[str, ...]],
    environment_dependencies: dict[str, tuple[str, ...]],
    metadata: dict[str, tuple[str, str]],
) -> list[ExtensionView]:
    """Show configured entries whose packages are not extension-environment direct."""
    try:
        settings = config.load(root / "data/config.yaml").config
    except config.ConfigError, OSError:
        return []
    grouped: dict[str, list[tuple[str, Entry]]] = {}
    for module, (owner, entry) in config.extension_records(settings, section).items():
        if owner is None or owner == "@builtin":
            continue
        name = canonical_name(owner)
        if name in seen:
            continue
        distribution = installed.get(name)
        if distribution is None or not owns_module(distribution, module):
            continue
        grouped.setdefault(owner, []).append((module, entry))
    views = []
    for owner, rows in grouped.items():
        key = canonical_name(owner)
        distribution = installed.get(key)
        required_by = tuple(
            sorted(
                {
                    *dependencies.get(key, ()),
                    *environment_dependencies.get(key, ()),
                }
            )
        )
        if required_by and kind == "adapter":
            continue
        identity = _variant_identities(tuple(module for module, _ in rows), metadata)
        variants = tuple(
            ExtensionVariant(
                id=module,
                label=_variant_label(module),
                enabled=entry.load == "enabled",
                runtime=runtime.get(module, "not_attempted"),
                config=ConfigTarget(section=section, module=module, package=owner),
                name=identity[module][0],
                description=identity[module][1],
            )
            for module, entry in rows
        )
        name, description = _view_identity(
            owner,
            tuple(module for module, _ in rows),
            identity,
            _description(distribution),
        )
        views.append(
            ExtensionView(
                id=owner,
                kind=kind,
                origin="dependency" if required_by else "application",
                name=name,
                description=description,
                version=distribution.version if distribution else None,
                enabled=any(item.enabled for item in variants),
                runtime=_runtime(variants),
                variants=variants,
                extras=ExtrasView(
                    available=_available_extras(distribution),
                    editable=False,
                ),
                config=variants[0].config if variants else None,
                required_by=required_by,
                entry_actions=("configure",)
                if required_by
                else ("enable", "disable", "configure"),
            )
        )
    return views


def _top_level_modules(modules: Iterable[str]) -> tuple[str, ...]:
    """Retain the outer entry when a dependency also exposes nested subplugins."""
    values = tuple(dict.fromkeys(modules))
    return tuple(
        module
        for module in values
        if not any(
            other != module and module.startswith(f"{other}.") for other in values
        )
    )


def _dependency_views(  # noqa: PLR0913, PLR0917 - explicit read-model inputs.
    installed: dict[str, Distribution],
    application: dict[str, Distribution],
    managed: set[str],
    environment_dependencies: dict[str, tuple[str, ...]],
    application_dependencies: dict[str, tuple[str, ...]],
    runtime: dict[str, RuntimeStatus],
    kind: Kind,
    section: Section,
    seen: set[str],
    metadata: dict[str, tuple[str, str]],
) -> list[ExtensionView]:
    """Project transitive plugin entries as configuration-only dependencies."""
    if kind != "plugin":
        return []
    candidates: dict[str, tuple[Distribution, tuple[str, ...]]] = {}
    for name, distribution in installed.items():
        if name in seen or name in managed:
            continue
        entries = tuple(
            item for item in extension_entries(distribution) if item[0] == kind
        )
        if not entries:
            continue
        required_by = tuple(
            sorted(
                {
                    *environment_dependencies.get(name, ()),
                    *application_dependencies.get(name, ()),
                }
            )
        )
        candidates[name] = (distribution, required_by)
    for name, distribution in application.items():
        if name in seen or name in managed or name in candidates:
            continue
        required_by = application_dependencies.get(name, ())
        if not required_by:
            continue
        entries = tuple(
            item for item in extension_entries(distribution) if item[0] == kind
        )
        if not entries:
            continue
        candidates[name] = (distribution, required_by)
    views = []
    for name, (distribution, required_by) in candidates.items():
        modules = _top_level_modules(
            module
            for entry_kind, module in extension_entries(distribution)
            if entry_kind == kind
        )
        identity = _variant_identities(modules, metadata)
        variants = tuple(
            ExtensionVariant(
                id=module,
                label=_variant_label(module),
                enabled=False,
                runtime=runtime.get(module, "not_attempted"),
                config=ConfigTarget(section=section, module=module, package=name),
                name=identity[module][0],
                description=identity[module][1],
            )
            for module in modules
        )
        display_name, description = _view_identity(
            name,
            modules,
            identity,
            _description(distribution),
        )
        views.append(
            ExtensionView(
                id=name,
                kind=kind,
                origin="dependency",
                name=display_name,
                description=description,
                version=distribution.version,
                enabled=False,
                runtime=_runtime(variants),
                variants=variants,
                extras=ExtrasView(
                    available=_available_extras(distribution),
                    editable=False,
                ),
                config=variants[0].config if variants else None,
                required_by=required_by,
                entry_actions=("configure",),
            )
        )
    return views


def _builtin_views(
    root: Path,
    runtime: dict[str, RuntimeStatus],
    metadata: dict[str, tuple[str, str]],
) -> list[ExtensionView]:
    """Show Apeiria's own plugins as read-only entries without a distribution."""
    try:
        settings = config.load(root / "data/config.yaml").config
    except config.ConfigError, OSError:
        settings = None
    configured = {}
    if settings is not None:
        for module, (owner, entry) in config.extension_records(
            settings, "plugins"
        ).items():
            if owner == "@builtin":
                configured[module] = entry
    views = []
    for module in BUILTINS:
        entry = configured.get(module)
        enabled = True if entry is None else entry.load == "enabled"
        plugin_name, description = metadata.get(module, (module.rsplit(".", 1)[-1], ""))
        variant = ExtensionVariant(
            id=module,
            label=plugin_name or module.rsplit(".", 1)[-1],
            enabled=enabled,
            runtime=runtime.get(module, "not_attempted"),
            config=ConfigTarget(section="plugins", module=module, package=module),
            name=plugin_name,
            description=description,
        )
        views.append(
            ExtensionView(
                id=module,
                kind="plugin",
                origin="builtin",
                name=plugin_name or module.rsplit(".", 1)[-1],
                description=description,
                version=None,
                enabled=enabled,
                runtime=_runtime((variant,)),
                variants=(variant,),
                config=variant.config,
                entry_actions=("enable", "disable", "configure"),
            )
        )
    return views


def _plugin_metadata() -> dict[str, tuple[str, str]]:
    """Read author-provided identity from currently loaded native plugins."""
    import nonebot

    return {
        plugin.module_name: (
            plugin.metadata.name,
            plugin.metadata.description,
        )
        for plugin in nonebot.get_loaded_plugins()
        if plugin.metadata is not None
    }


def _variant_identities(
    modules: Iterable[str], metadata: dict[str, tuple[str, str]]
) -> dict[str, tuple[str, str]]:
    """Pair each native module with its optional author-provided identity."""
    return {module: metadata.get(module, ("", "")) for module in modules}


def _view_identity(
    fallback: str,
    modules: tuple[str, ...],
    identity: dict[str, tuple[str, str]],
    fallback_description: str,
) -> tuple[str, str]:
    """Prefer one loaded plugin's identity without renaming multi-entry packages."""
    if len(modules) != 1:
        return fallback, fallback_description
    name, description = identity[modules[0]]
    return name or fallback, description or fallback_description


def _installed(*, path: Path | None = None) -> dict[str, Distribution]:
    """Read one interpreter environment without making it a user-facing fact."""
    try:
        items = distributions(path=[str(path)]) if path is not None else distributions()
        return {
            canonical_name(distribution.metadata["Name"]): distribution
            for distribution in items
            if distribution.metadata.get("Name")
        }
    except AttributeError, OSError, ValueError:
        return {}


def _description(distribution: Distribution | None) -> str:
    """Read one distribution summary without treating metadata as required."""
    if distribution is None:
        return ""
    summary = distribution.metadata.get("Summary")
    return summary.strip() if isinstance(summary, str) else ""


def _available_extras(distribution: Distribution | None) -> tuple[str, ...]:
    """Read user-selectable extras and hide conventional development groups."""
    if distribution is None:
        return ()
    values = distribution.metadata.get_all("Provides-Extra") or ()
    return feature_extras(values)


def _variant_label(module: str) -> str:
    """Derive a short protocol or module label without changing the identity."""
    suffix = module.rsplit(".", 1)[-1]
    if suffix.startswith("v") and suffix[1:].isdigit():
        return suffix.upper()
    return suffix


def _runtime(
    variants: tuple[ExtensionVariant, ...],
) -> Literal["not_attempted", "loading", "loaded", "failed"]:
    """Collapse variant observations into one conservative package status."""
    states = {item.runtime for item in variants}
    if "failed" in states:
        return "failed"
    if "loading" in states:
        return "loading"
    if "loaded" in states:
        return "loaded"
    return "not_attempted"
