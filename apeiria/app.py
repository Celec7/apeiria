"""Assemble one native NoneBot application and its management resources."""

import asyncio
import os
import sys
from contextlib import ExitStack, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

import nonebot
from nonebot.drivers import Driver
from pydantic import ValidationError

from apeiria.access.service import Access
from apeiria.admin import read_credentials
from apeiria.assembly.build import assemble
from apeiria.compat import CompatibilityError, verify_nonebot
from apeiria.config import (
    ConfigError,
    disabled_modules,
    load,
    native,
)
from apeiria.db import DbWriteGate, upgrade
from apeiria.development import Watcher
from apeiria.extensions.activation.loader import (
    PluginLoadError,
    discover,
    load_adapters,
)
from apeiria.extensions.activation.loader import load as load_extensions
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.presence import present_modules
from apeiria.extensions.runtime.runtime import install as observe_plugins
from apeiria.messaging.attachments.store import Attachments
from apeiria.restart import Restart
from apeiria.startup import Plan
from apeiria.superusers.claims import Claims
from apeiria.superusers.native import install as install_superuser_native
from apeiria.superusers.service import Superusers
from apeiria.updates.records import history
from apeiria.updates.records.gate import UpdateGate

if TYPE_CHECKING:
    from apeiria.assembly.state import AppState


def configure(  # noqa: C901, PLR0915 - explicit startup dependency ordering.
    root: Path,
    *,
    reload: bool = False,
    restart: Restart | None = None,
    require_loaded_plugins: bool = False,
) -> Driver:
    """Prepare a native Driver with explicit database and management ownership.

    Args:
        root: Home directory containing configuration and runtime data.
        reload: Whether to monitor application and associated plugin sources.
        restart: Process-owned restart request and resource cleanup evidence.
        require_loaded_plugins: Whether a failed native plugin load blocks startup.

    Returns:
        The configured native Driver, without starting its lifecycle.
    """
    try:
        verify_nonebot()
    except CompatibilityError as exc:
        raise ConfigError(str(exc)) from exc
    root = root.resolve()
    restart = restart or Restart()
    os.chdir(root)
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    snapshot = load(root / "data/config.yaml")
    config = snapshot.config
    read_credentials(root / "data/admin.json")
    path = root / config.apeiria.database
    environment = Environment(root)
    superusers = Superusers(config.nonebot.get("superusers", ()))
    claims = Claims(root, superusers)

    def attach() -> None:
        """Attach an existing extension project without implicit installation."""
        if environment.manifest.exists():
            environment.attach()

    def initialize() -> None:
        """Initialize the native framework with the resolved configuration."""
        try:
            present = present_modules(config, root)
            nonebot.init(_env_file=(), **native(config, present=present))
            install_superuser_native(superusers)
        except ValidationError as exc:
            message = "NoneBot 配置无效，请检查 data/config.yaml 中的 nonebot 设置"
            raise ConfigError(message) from exc

    plan = Plan()
    plan.add("database", lambda: upgrade(path))
    plan.add("extensions", attach)
    plan.add("nonebot", initialize, depends=["extensions"])

    runtime: AppState | None = None
    startup_cleanup = ExitStack()

    def install() -> None:
        """Build the owner graph and mount management resources once."""
        nonlocal runtime
        watcher = None
        if reload:
            plugins = root / "plugins"
            plugins.mkdir(exist_ok=True)
            sources = [plugins, *environment.editable_paths()]
            package = root / "apeiria"
            if package.is_dir():
                sources.insert(0, package)
            watcher = Watcher(
                sources,
                restart.request,
                inhibit=root / history.ROOT / history.CURRENT,
            )
            startup_cleanup.callback(watcher.close)
        gate = UpdateGate.from_root(root)
        runtime = assemble(
            root,
            path,
            restart,
            watcher,
            snapshot=snapshot,
            superusers=superusers,
            claims=claims,
            update_gate=gate,
            cleanup=startup_cleanup,
        )
        if gate is not None and runtime is not None:
            runtime.database.gate.begin_verification()
            gate.bind(runtime.database.gate.allow_writes)
            gate.install()

    def policy() -> None:
        """Observe and guard plugin imports before application dependencies load."""
        observer = observe_plugins(
            root, disabled_modules(config, "plugins"), discover(root, config)
        )
        startup_cleanup.callback(observer.close)

    plan.add("plugin-policy", policy, depends=["nonebot"])
    plan.add(
        "adapters", lambda: load_adapters(config, root=root), depends=["plugin-policy"]
    )
    plan.add("app", install, depends=["database", "adapters"])

    def plugins() -> None:
        """Load native plugins and bind the optional shipped administration commands."""
        failures = load_extensions(root, config)
        if require_loaded_plugins and failures:
            raise PluginLoadError(failures)
        assert runtime is not None
        _bind_plugins(
            restart,
            runtime.attachments,
            runtime.access,
            superusers,
            claims,
            runtime.database.gate,
        )

    plan.add("plugins", plugins, depends=["app"])
    guard = environment.lock() if environment.manifest.exists() else nullcontext()
    with startup_cleanup, guard:
        plan.run()
        startup_cleanup.pop_all()
    return nonebot.get_driver()


def _bind_plugins(
    restart: Restart,
    attachments: Attachments,
    access: Access,
    superusers: Superusers,
    claims: Claims,
    gate: DbWriteGate,
) -> None:
    """Pass concrete capabilities only to shipped plugins loaded by NoneBot."""
    if nonebot.get_plugin_by_module_name("apeiria.plugins.help") is not None:
        from apeiria.plugins.help import bind_access, bind_tools

        bind_access(access)
        bind_tools(superusers)
    if nonebot.get_plugin_by_module_name("apeiria.plugins.requests") is not None:
        from apeiria.plugins.requests.runtime import requests

        requests.bind_superusers(superusers)
    if nonebot.get_plugin_by_module_name("apeiria.plugins.admin") is not None:
        from apeiria.plugins.admin import bind_claims, bind_restart

        bind_restart(restart)
        bind_claims(claims)
    if nonebot.get_plugin_by_module_name("apeiria.plugins.relay") is not None:
        from apeiria.plugins.relay import bind_attachments
        from apeiria.plugins.relay.commands import (
            bind_superusers as bind_relay_superusers,
        )

        bind_attachments(attachments)
        bind_relay_superusers(superusers)
    if nonebot.get_plugin_by_module_name("apeiria.plugins.sudo") is not None:
        from apeiria.plugins.sudo import Operations, bind_access, bind_operations

        operations = Operations(gate)
        bind_operations(operations)
        bind_access(access)
        nonebot.get_driver().on_startup(operations.recover)


def run(root: Path, *, reload: bool = False) -> None:
    """Run the native Driver and finish any restart after clean resource release.

    Args:
        root: Application directory passed to configuration and plugin loading.
        reload: Whether source changes should request a native process restart.
    """
    root = root.resolve()
    environment = Environment(root)
    if environment.manifest.is_file():
        asyncio.run(environment.reconcile())
    restart = Restart(managed=True)
    driver = configure(root, reload=reload, restart=restart)
    interrupted = False
    try:
        driver.run()
    except KeyboardInterrupt:
        interrupted = True
    restart.finish()
    if interrupted:
        raise KeyboardInterrupt
