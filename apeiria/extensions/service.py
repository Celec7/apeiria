"""Own the extension management boundary and its single environment writer."""

from pathlib import Path

from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.install.install import install
from apeiria.extensions.install.mutations import Mutations
from apeiria.extensions.install.uninstall import uninstall
from apeiria.extensions.install.update import (
    follow,
    set_requirement,
    set_revision,
    set_source,
    set_version,
    update,
)
from apeiria.extensions.types import (
    InstallResult,
    Kind,
    PackageRef,
    Source,
    UninstallResult,
    UpdateResult,
)

__all__ = ["Extensions"]


class Extensions:
    """Own one instance's extension root and serialize every environment writer."""

    def __init__(
        self,
        root: Path,
        *,
        mutations: Mutations | None = None,
    ) -> None:
        """Bind the application root and shared single-writer gate.

        Args:
            root: Application directory owning the extension project.
            mutations: Shared single-writer gate; a private gate is owned when absent.
        """
        self.root = root.resolve()
        self._mutations = mutations if mutations is not None else Mutations()

    async def initialize(self) -> None:
        """Create or synchronize the independent environment project."""
        environment = Environment(self.root)
        async with self._mutations.enter():
            await environment.initialize()

    async def sync(self) -> None:
        """Refresh shared constraints, relock, and synchronize the environment."""
        environment = Environment(self.root)
        async with self._mutations.enter():
            await environment.sync()

    async def install_dependency(self, source: Source) -> PackageRef:
        """Install one source without registering a native entry."""
        environment = Environment(self.root)
        async with self._mutations.enter():
            return await environment.install(source)

    async def install(
        self,
        source: Source,
        *,
        module: str | None = None,
        kind: Kind | None = None,
        variant: str | None = None,
        extras: tuple[str, ...] = (),
        enabled: bool = True,
    ) -> InstallResult:
        """Install one source and select one unambiguous native entry.

        Args:
            source: Explicit package source.
            module: Optional native entry chosen by a caller or catalog.
            kind: Optional user-facing plugin or Adapter category.
            variant: Optional protocol or module suffix selected by the store.
            extras: Optional feature extras merged into an index requirement.
            enabled: Whether the installation intent also enables an entry.
        """
        return await install(
            self.root,
            source,
            module=module,
            kind=kind,
            variant=variant,
            extras=extras,
            enabled=enabled,
            mutations=self._mutations,
        )

    async def uninstall(
        self, package: str, *, keep_config: bool = False
    ) -> UninstallResult:
        """Remove one direct requirement and optionally its configuration group.

        Args:
            package: Direct distribution name to remove.
            keep_config: Retain the target distribution's grouped configuration.
        """
        return await uninstall(
            self.root,
            package,
            keep_config=keep_config,
            mutations=self._mutations,
        )

    async def update(self, package: str) -> UpdateResult:
        """Upgrade one direct package within its current source and constraints."""
        return await update(self.root, package, mutations=self._mutations)

    async def set_version(self, package: str, version: str) -> UpdateResult:
        """Pin one direct index package to an exact version."""
        return await set_version(self.root, package, version, mutations=self._mutations)

    async def follow(self, package: str) -> UpdateResult:
        """Remove every version constraint from one direct package."""
        return await follow(self.root, package, mutations=self._mutations)

    async def set_requirement(
        self,
        package: str,
        *,
        specifier: str | None = None,
        extras: tuple[str, ...] | None = None,
    ) -> UpdateResult:
        """Edit one direct index requirement while preserving omitted fields.

        Args:
            package: Direct distribution name to edit.
            specifier: Replacement version specifier, or ``None`` to keep it.
            extras: Replacement optional features, or ``None`` to keep them.
        """
        return await set_requirement(
            self.root,
            package,
            specifier=specifier,
            extras=extras,
            mutations=self._mutations,
        )

    async def set_source(self, package: str, source: Source) -> UpdateResult:
        """Replace one direct package source while preserving its loading policy."""
        return await set_source(self.root, package, source, mutations=self._mutations)

    async def set_revision(self, package: str, revision: str) -> UpdateResult:
        """Switch one existing Git source to a branch, tag or commit."""
        return await set_revision(
            self.root, package, revision, mutations=self._mutations
        )
