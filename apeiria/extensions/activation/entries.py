"""Own native entry discovery, selection and grouped configuration changes."""

from importlib.metadata import distributions
from pathlib import Path
from typing import Literal

from apeiria import config
from apeiria.extensions.activation.loader import (
    Change,
    Kind,
    config_models,
    save_enabled,
)
from apeiria.extensions.environment.distributions import find_distribution
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.availability import available_modules
from apeiria.extensions.inventory.dependencies import (
    application_distributions,
    dependency_owners,
    distribution_for,
)
from apeiria.extensions.inventory.modules import (
    extension_entries,
    owns_module,
)
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.inventory.presence import present_modules
from apeiria.extensions.types import (
    EntryCandidate,
    EntryRef,
    ExtensionError,
)

__all__ = [
    "adopt",
    "application_candidates",
    "candidates",
    "cleanup_group",
    "enable",
    "set_enabled",
]


def candidates(root: Path, package: str) -> tuple[EntryCandidate, ...]:
    """Discover statically identifiable plugin and Adapter entries in one package."""
    environment = Environment(root)
    distribution = find_distribution(environment.site_packages, package)
    if distribution is None:
        message = "发行包未安装，无法发现入口"
        raise ExtensionError(message)
    modules = extension_entries(distribution)
    present = available_modules(root, (module for _, module in modules))
    return tuple(
        EntryCandidate(kind=kind, module=module, available=module in present)
        for kind, module in modules
    )


def enable(
    root: Path,
    package: str,
    kind: Kind,
    module: str,
    *,
    enabled: bool = True,
) -> EntryRef:
    """Enable or disable one proven entry and retain its native options."""
    environment = Environment(root)
    with environment.lock():
        owner = package if package.startswith("@") else canonical_name(package)
        if not package.startswith("@"):
            distribution = find_distribution(environment.site_packages, package)
            if distribution is None or not owns_module(distribution, module):
                message = "已安装发行包未提供所选模块"
                raise ExtensionError(message)
            for other in distributions(path=[str(environment.site_packages)]):
                name = canonical_name(other.metadata.get("Name", ""))
                if name != canonical_name(package) and owns_module(other, module):
                    message = "多个发行包提供所选模块，无法确认归属"
                    raise ExtensionError(message)
        try:
            snapshot = config.load(root / "data/config.yaml")
            save_enabled(
                root,
                Change(
                    kind=kind,
                    module=module,
                    enabled=enabled,
                    expected_revision=snapshot.revision,
                ),
                package=owner,
            )
        except config.ConfigError as exc:
            message = f"无法写入扩展加载策略：{exc}"
            raise ExtensionError(message) from exc
    present = available_modules(root, (module,))
    return EntryRef(
        kind=kind,
        module=module,
        enabled=enabled,
        available=module in present,
        load="enabled" if enabled else "disabled",
    )


def set_enabled(
    root: Path,
    module: str,
    kind: Kind,
    *,
    enabled: bool,
) -> EntryRef:
    """Change one already configured entry without rediscovering its package."""
    try:
        snapshot = config.load(root / "data/config.yaml")
        save_enabled(
            root,
            Change(
                kind=kind,
                module=module,
                enabled=enabled,
                expected_revision=snapshot.revision,
            ),
        )
    except config.ConfigError as exc:
        message = f"无法写入扩展加载策略：{exc}"
        raise ExtensionError(message) from exc
    present = available_modules(root, (module,))
    return EntryRef(
        kind=kind,
        module=module,
        enabled=enabled,
        available=module in present,
        load="enabled" if enabled else "disabled",
    )


def application_candidates(root: Path, package: str) -> tuple[EntryCandidate, ...]:
    """Discover static entries in one application-environment distribution."""
    distribution = distribution_for(package)
    if distribution is None:
        raise ExtensionError("应用环境未安装此发行包")
    modules = extension_entries(distribution)
    present = available_modules(root, (module for _, module in modules))
    return tuple(
        EntryCandidate(kind=kind, module=module, available=module in present)
        for kind, module in modules
    )


def adopt(
    root: Path,
    package: str,
    kind: Kind,
    module: str,
    *,
    enabled: bool = True,
) -> EntryRef:
    """Register one configured entry for an application-environment package.

    Adoption only writes configuration. It never installs, updates or removes
    the application distribution, and it rejects transitive dependencies.
    """
    owner = canonical_name(package)
    distribution = distribution_for(package)
    if distribution is None:
        raise ExtensionError("应用环境未安装此发行包")
    if find_distribution(Environment(root).site_packages, package) is not None:
        raise ExtensionError("扩展环境已安装此发行包，请使用扩展管理")
    if dependency_owners(application_distributions().values()).get(owner):
        raise ExtensionError("依赖包不能登记为独立入口")
    if not owns_module(distribution, module):
        raise ExtensionError("所选发行包未提供此入口")
    if (kind, module) not in extension_entries(distribution):
        raise ExtensionError("入口类型与静态声明不一致")
    section = "plugins" if kind == "plugin" else "adapters"
    try:
        snapshot = config.load(root / "data/config.yaml")
        if module in config.extension_records(snapshot.config, section):
            raise ExtensionError("此入口已经登记")
        save_enabled(
            root,
            Change(
                kind=kind,
                module=module,
                enabled=enabled,
                expected_revision=snapshot.revision,
            ),
            package=owner,
        )
    except config.ConfigError as exc:
        message = f"无法登记入口：{exc}"
        raise ExtensionError(message) from exc
    present = available_modules(root, (module,))
    return EntryRef(
        kind=kind,
        module=module,
        enabled=enabled,
        available=module in present,
        load="enabled" if enabled else "disabled",
    )


def cleanup_group(root: Path, package: str) -> tuple[EntryRef, ...]:
    """Remove exactly one distribution's grouped entries and no dependency groups."""
    environment = Environment(root)
    owner = canonical_name(package)
    with environment.lock():
        try:
            snapshot = config.load(root / "data/config.yaml")
            selected: dict[Literal["plugins", "adapters"], list[str]] = {
                "plugins": [],
                "adapters": [],
            }
            removed: list[EntryRef] = []
            for kind, section in (("plugin", "plugins"), ("adapter", "adapters")):
                for module, (group_owner, entry) in config.extension_records(
                    snapshot.config, section
                ).items():
                    if group_owner is None or canonical_name(group_owner) != owner:
                        continue
                    selected[section].append(module)
                    removed.append(
                        EntryRef(
                            kind=kind,
                            module=module,
                            enabled=entry.load == "enabled",
                            available=False,
                            load=entry.load,
                        )
                    )
            if not removed:
                return ()
            config.forget_extensions(
                root / "data/config.yaml",
                selected,
                expected_revision=snapshot.revision,
                models=config_models(snapshot.config),
                present=present_modules(snapshot.config, root),
            )
        except config.ConfigError as exc:
            message = f"无法清理扩展配置：{exc}"
            raise ExtensionError(message) from exc
    return tuple(removed)
