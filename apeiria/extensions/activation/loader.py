"""Select extension modules and delegate registration and loading to NoneBot."""

import pkgutil
import sys
from importlib import import_module
from pathlib import Path

import nonebot
from nonebot.adapters import Adapter
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field

from apeiria import config
from apeiria.extension_entries import Entry
from apeiria.extensions.inventory.availability import available_modules
from apeiria.extensions.inventory.modules import configuration_owner
from apeiria.extensions.inventory.naming import MODULE_PATTERN
from apeiria.extensions.inventory.presence import present_modules
from apeiria.extensions.runtime.runtime import current, install
from apeiria.extensions.types import ExtensionError, Kind
from apeiria.platforms import supports_adapter
from apeiria.plugins import BUILTINS, protects_application_dependency

__all__ = [
    "Change",
    "Kind",
    "PluginLoadError",
    "config_models",
    "discover",
    "load",
    "load_adapters",
    "save_enabled",
]

CORE_ADAPTER = "apeiria.webchat.adapter"


class PluginLoadError(ExtensionError):
    """Identify expected plugins that failed native loading."""

    def __init__(self, failures: tuple[tuple[str, str], ...]) -> None:
        """Retain module names and failure codes without exception text."""
        self.failures = failures
        details = "、".join(f"{name} ({code})" for name, code in failures)
        super().__init__(f"候选插件加载失败：{details}")


class Change(BaseModel):
    """Request one entry loading-policy change without replacing its options."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Kind
    module: str = Field(max_length=256, pattern=MODULE_PATTERN)
    enabled: bool
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


def local_plugins(root: Path) -> tuple[str, ...]:
    """List immediate local Python modules without importing plugin code."""
    return tuple(
        sorted(
            f"plugins.{entry.name}"
            for entry in pkgutil.iter_modules([str(root / "plugins")])
            if not entry.name.startswith("_")
        )
    )


def discover(root: Path, settings: config.Config) -> set[str]:
    """Identify native plugin modules independently of configuration presence."""
    defaults = set(BUILTINS) | set(local_plugins(root))
    defaults.difference_update(config.extension_records(settings, "plugins"))
    candidates = defaults | config.active_modules(settings, "plugins")
    present = available_modules(root, candidates)
    configured = set(config.extension_records(settings, "plugins"))
    present = (present - configured) | (present & present_modules(settings, root))
    return set(present)


def load_adapters(settings: config.Config, *, root: Path) -> None:
    """Register selected native Adapters before application dependencies load."""
    present = present_modules(settings, root)
    for module in config.active_modules(settings, "adapters"):
        if module not in present:
            logger.warning(
                "Adapter entry {} is missing; retained options are inactive", module
            )
            continue
        if config.blocked_by(module, config.disabled_modules(settings, "adapters")):
            continue
        adapter = getattr(import_module(module), "Adapter", None)
        if not isinstance(adapter, type) or not issubclass(adapter, Adapter):
            reason = f"Adapter 模块 {module} 未导出原生 Adapter 类"
            raise ExtensionError(reason)
        nonebot.get_driver().register_adapter(adapter)
        if observer := current():
            observer.mark_loaded(module)
        name = adapter.get_name()
        if not supports_adapter(name):
            logger.warning(
                "Adapter {} is not supported by this build; its events are isolated",
                name,
            )


def load(root: Path, settings: config.Config) -> tuple[tuple[str, str], ...]:
    """Load allowed native plugins without redeclaring already loaded dependencies."""
    runtime = install(
        root, config.disabled_modules(settings, "plugins"), discover(root, settings)
    )
    selected = {
        module
        for module in discover(root, settings)
        if not config.blocked_by(module, config.disabled_modules(settings, "plugins"))
    }
    selected.difference_update(
        plugin.module_name for plugin in nonebot.get_loaded_plugins()
    )
    nonebot.load_all_plugins(selected, ())
    failures = runtime.finish(selected)
    return tuple(
        (module, failure.error_type or failure.kind) for module, failure in failures
    )


def save_enabled(
    root: Path,
    change: Change,
    *,
    preserve_policy: bool = False,
    package: str | None = None,
) -> None:
    """Persist policy and retain the confirmed module identity.

    Args:
        root: Application directory owning the single configuration source.
        change: Revision-bound loading policy change.
        preserve_policy: Whether reinstallation retains existing startup intent.
        package: Confirmed distribution identity supplied by an installation.
    """
    if change.module == CORE_ADAPTER:
        reason = "WebChat Adapter 由应用管理"
        raise ExtensionError(reason)
    path = root / "data/config.yaml"
    snapshot = config.load(path)
    _save_grouped_selection(
        root, snapshot, change, package, preserve_policy=preserve_policy
    )


def _save_grouped_selection(
    root: Path,
    snapshot: config.Snapshot,
    change: Change,
    package: str | None,
    *,
    preserve_policy: bool,
) -> None:
    """Persist one grouped policy without flattening package ownership."""
    section = f"{change.kind}s"
    if not change.enabled and protects_application_dependency(change.module):
        raise ExtensionError("此入口由应用启动依赖，不能关闭")
    parent = config.blocked_by(
        change.module,
        tuple(
            name
            for name in config.disabled_modules(snapshot.config, section)
            if name != change.module
        ),
    )
    if change.enabled and parent:
        raise ExtensionError("此入口仍受已关闭的父入口限制")
    previous = config.extension_records(snapshot.config, section).get(change.module)
    owner = package or (previous[0] if previous else None)
    owner = owner or configuration_owner(root, change.module)
    entry = previous[1] if previous else Entry(load="enabled")
    if not preserve_policy or previous is None:
        entry = entry.model_copy(
            update={"load": "enabled" if change.enabled else "disabled"}
        )
    config.put_extension(snapshot.config, section, change.module, entry, owner=owner)
    present = present_modules(snapshot.config, root)
    if package is not None and change.module not in present:
        raise ExtensionError("所选发行包没有提供当前入口文件，请检查来源或同名本地文件")
    config.native(snapshot.config, present=present)
    config.save(
        snapshot.config,
        root / "data/config.yaml",
        expected_revision=change.expected_revision,
    )


def config_models(
    settings: config.Config,
) -> dict[tuple[str, str], type[BaseModel]]:
    """Read exposed config models from native loaded modules without importing code."""
    from nonebot.config import Config as NativeConfig

    result: dict[tuple[str, str], type[BaseModel]] = {
        ("nonebot", "nonebot"): NativeConfig
    }
    for plugin in nonebot.get_loaded_plugins():
        model = plugin.metadata.config if plugin.metadata else None
        if model is not None:
            result[("plugins", plugin.module_name)] = model
    try:
        adapters = nonebot.get_adapters()
    except ValueError:
        return result
    for adapter in adapters.values():
        module = sys.modules.get(type(adapter).__module__)
        model = getattr(module, "Config", None)
        if not isinstance(model, type) or not issubclass(model, BaseModel):
            continue
        names = set(config.extension_records(settings, "adapters"))
        for name in names:
            loaded = sys.modules.get(name)
            if loaded and vars(loaded).get("Adapter") is type(adapter):
                result[("adapters", name)] = model
    return result
