"""Observe native plugin imports and enforce an instance-owned loading blacklist."""

import importlib.abc
import importlib.machinery
import inspect
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import FrameType, ModuleType
from typing import Literal

import nonebot
import nonebot.plugin
import nonebot.plugin.load as native_load
from nonebot.plugin.manager import PluginLoader
from pydantic import BaseModel, ConfigDict

from apeiria.config import blocked_by
from apeiria.extensions.types import ExtensionError

__all__ = [
    "Dependency",
    "Failure",
    "Observation",
    "Runtime",
    "State",
    "current",
    "install",
]

State = Literal["not_attempted", "loading", "loaded", "failed"]


class Failure(BaseModel):
    """Explain a loading failure without exposing exception messages or settings."""

    model_config = ConfigDict(frozen=True)
    kind: Literal["disabled", "dependency_failed", "load_failed"]
    module: str | None = None
    error_type: str | None = None


class Dependency(BaseModel):
    """Describe one observed require result, independently of nesting."""

    model_config = ConfigDict(frozen=True)
    module: str
    state: Literal["loading", "loaded", "failed"]
    failure: Failure | None = None


class Observation(BaseModel):
    """Detach current loading and dependency facts for a single plugin."""

    model_config = ConfigDict(frozen=True)
    state: State = "not_attempted"
    failure: Failure | None = None
    dependencies: tuple[Dependency, ...] = ()
    dependents: tuple[str, ...] = ()
    required_by_app: bool = False


class _DisabledError(ExtensionError):
    """Reject an import forbidden by the current instance's loading blacklist."""

    def __init__(self, module: str, rule: str) -> None:
        """Identify the blocked module and configured rule without settings."""
        self.module = module
        self.rule = rule
        super().__init__(f"插件 {module} 已被加载黑名单 {rule} 禁用")


class _Loader(importlib.abc.Loader):
    """Observe execution while leaving native registration and cleanup intact."""

    def __init__(self, runtime: Runtime, module: str, native: PluginLoader) -> None:
        """Retain the original loader and instance observation owner."""
        self.runtime = runtime
        self.module = module
        self.native = native

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType | None:
        """Delegate native module creation without importing another module."""
        return self.native.create_module(spec)

    def exec_module(self, module: ModuleType) -> None:
        """Record actual execution, preserving native exceptions and registry facts."""
        self.runtime.states[self.module] = "loading"
        try:
            self.native.exec_module(module)
        except BaseException as exc:
            self.runtime.states[self.module] = "failed"
            cause = self.runtime._causes.pop(self.module, None)
            if cause is None or not _caused_by(exc, cause):
                self.runtime.failures[self.module] = Failure(
                    kind="load_failed", error_type=type(exc).__name__
                )
            raise
        self.runtime._causes.pop(self.module, None)
        self.runtime.states[self.module] = "loaded"
        self.runtime.failures.pop(self.module, None)

    def __getattr__(self, name: str) -> object:
        """Preserve native source, resource, and inspection protocols."""
        return getattr(self.native, name)


class _Finder(importlib.abc.MetaPathFinder):
    """Guard blacklisted imports and observe NoneBot's native plugin specs."""

    def __init__(self, runtime: Runtime) -> None:
        """Bind a single instance without maintaining another plugin registry."""
        self.runtime = runtime

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: ModuleType | None = None,
    ) -> importlib.machinery.ModuleSpec | None:
        """Reject forbidden modules before execution and delegate native lookup."""
        self.runtime.check(fullname)
        for finder in sys.meta_path:
            if finder is self:
                continue
            spec = finder.find_spec(fullname, path, target)
            if spec is not None:
                if isinstance(spec.loader, PluginLoader):
                    spec.loader = _Loader(self.runtime, fullname, spec.loader)
                return spec
        return None


class Runtime:
    """Own immutable startup policy and dependency observations for one process."""

    def __init__(self, root: Path, blacklist: Sequence[str], modules: set[str]) -> None:
        """Capture startup intent before any application dependency is required."""
        self.root = root.resolve()
        self.blacklist = tuple(blacklist)
        self.modules = frozenset(modules)
        self.states: dict[str, State] = {}
        self.failures: dict[str, Failure] = {}
        self._causes: dict[str, BaseException] = {}
        self.edges: dict[tuple[str | None, str], Dependency] = {}
        self.finder = _Finder(self)
        self.original = native_load.require
        self.wrapper: Callable[[str], ModuleType] = self.require

    def check(self, module: str) -> None:
        """Reject a blacklisted module even when reached through another plugin."""
        if rule := blocked_by(module, self.blacklist):
            raise _DisabledError(module, rule)

    def _target(self, name: str) -> str:
        """Resolve native plugin identifiers using observed public managers."""
        plugin = nonebot.get_plugin(name)
        if plugin is not None:
            return plugin.module_name
        for plugin in nonebot.get_loaded_plugins():
            if module := plugin.manager.controlled_modules.get(name):
                return module
        return name

    def require(self, name: str) -> ModuleType:
        """Observe dependency requests while preserving native require behavior."""
        frame = inspect.currentframe()
        try:
            caller = _caller(frame.f_back if frame else None)
        finally:
            del frame
        target = self._target(name)
        key = (caller, target)
        previous = self.edges.get(key)
        self.edges[key] = Dependency(module=target, state="loading")
        try:
            self.check(target)
            module = self.original(name)
        except BaseException as exc:
            rule = blocked_by(target, self.blacklist)
            failure = Failure(
                kind="disabled" if rule else "dependency_failed",
                module=rule or target,
                error_type=type(exc).__name__,
            )
            self.edges[key] = Dependency(module=target, state="failed", failure=failure)
            if not rule and target not in {
                plugin.module_name for plugin in nonebot.get_loaded_plugins()
            }:
                self.states[target] = "failed"
                self.failures.setdefault(
                    target, Failure(kind="load_failed", error_type=type(exc).__name__)
                )
            if caller is not None and self.states.get(caller) == "loading":
                self.failures[caller] = failure
                self._causes[caller] = exc
            raise
        actual = module.__name__
        if actual != target:
            self.edges.pop(key)
        # A repeated successful require remains the same dependency fact.
        self.edges[(caller, actual)] = (
            previous
            if previous and previous.state == "loaded" and previous.module == actual
            else Dependency(module=actual, state="loaded")
        )
        return module

    def observed_modules(self) -> set[str]:
        """List observed identities, including failed or forbidden dependencies."""
        return set(self.states) | {target for _, target in self.edges.copy()}

    def mark_loaded(self, module: str) -> None:
        """Record a native Adapter registered outside plugin-loader observation."""
        self.states[module] = "loaded"
        self.failures.pop(module, None)

    def snapshot(self, module: str, *, loaded: bool) -> Observation:
        """Project dependencies while giving native registration precedence."""
        state = "loaded" if loaded else self.states.get(module, "not_attempted")
        edges = self.edges.copy()
        return Observation(
            state=state,
            failure=self.failures.get(module) if state == "failed" else None,
            dependencies=tuple(
                edge
                for (caller, _), edge in sorted(
                    edges.items(), key=lambda item: (item[0][0] or "", item[0][1])
                )
                if caller == module
            ),
            dependents=tuple(
                sorted(
                    {
                        caller
                        for caller, target in edges
                        if caller is not None and target == module
                    }
                )
            ),
            required_by_app=(None, module) in edges,
        )

    def finish(self, selected: set[str]) -> tuple[tuple[str, Failure], ...]:
        """Reconcile batch results without guessing failures for unattempted items."""
        loaded = {plugin.module_name for plugin in nonebot.get_loaded_plugins()}
        failures = []
        for module in sorted(selected):
            if module in loaded:
                self.states[module] = "loaded"
                self.failures.pop(module, None)
            else:
                self.states[module] = "failed"
                failure = self.failures.setdefault(module, Failure(kind="load_failed"))
                failures.append((module, failure))
        return tuple(failures)

    def close(self) -> None:
        """Restore owned hooks without overwriting later third-party wrappers."""
        global _active  # noqa: PLW0603 - one process owns the installed import hooks.
        if self.finder in sys.meta_path:
            sys.meta_path.remove(self.finder)
        for owner in (nonebot, nonebot.plugin, native_load):
            if owner.require is self.wrapper:
                owner.require = self.original  # ty: ignore[invalid-assignment]
        if _active is self:
            _active = None


def _caused_by(error: BaseException, cause: BaseException) -> bool:
    """Match an observed require failure to the actual import exception chain."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if current is cause:
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _caller(frame: FrameType | None) -> str | None:
    """Find the nearest native plugin in a caller or its imported submodule."""
    try:
        while frame is not None:
            module = frame.f_globals.get("__name__", "")
            if module != __name__ and (
                plugin := nonebot.get_plugin_by_module_name(module)
            ):
                return plugin.module_name
            frame = frame.f_back
        return None
    finally:
        del frame


_active: Runtime | None = None


def current() -> Runtime | None:
    """Return the current process observation owner without creating a runtime."""
    return _active


def install(root: Path, blacklist: Sequence[str], modules: set[str]) -> Runtime:
    """Install policy and observation once, before any plugin imports.

    Hooks live until native shutdown. A different policy requires a new process;
    saving configuration never changes the running instance's import behavior.
    """
    global _active  # noqa: PLW0603 - one process owns the installed import hooks.
    if _active is not None:
        if _active.root != root.resolve() or _active.blacklist != tuple(blacklist):
            raise ExtensionError("插件加载策略已安装，请重启应用以更改")
        return _active
    driver = nonebot.get_driver()
    runtime = Runtime(root, blacklist, modules)
    for plugin in nonebot.get_loaded_plugins():
        runtime.check(plugin.module_name)
    sys.meta_path.insert(0, runtime.finder)
    for owner in (nonebot, nonebot.plugin, native_load):
        owner.require = runtime.wrapper  # ty: ignore[invalid-assignment]
    _active = runtime
    driver.on_shutdown(runtime.close)
    return runtime
