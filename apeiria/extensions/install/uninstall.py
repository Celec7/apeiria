"""Coordinate one extension uninstall across environment and configuration owners."""

from pathlib import Path

from apeiria.extensions.activation import entries
from apeiria.extensions.environment.distributions import find_distribution
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.install.mutations import Mutations
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.types import (
    EntryRef,
    ExtensionError,
    MutationResult,
    StageResult,
    UninstallResult,
)

__all__ = ["uninstall"]


async def uninstall(
    root: Path,
    package: str,
    *,
    keep_config: bool = False,
    mutations: Mutations | None = None,
) -> UninstallResult:
    """Remove one direct requirement and optionally clean its target config group.

    Args:
        root: Application directory owning the extension project.
        package: Direct distribution name to remove.
        keep_config: Retain the target distribution's grouped configuration.
        mutations: Shared single-mutation gate; a local gate is used when absent.
    """
    gate = mutations or Mutations()
    name = canonical_name(package)
    async with gate.enter():
        environment = Environment(root)
        await environment.uninstall(name)
        removed = find_distribution(environment.site_packages, name) is None
        stages = MutationResult(
            environment=StageResult(status="succeeded"),
            entries=StageResult(status="skipped"),
            config=StageResult(status="skipped"),
        )
        if not removed or keep_config:
            return UninstallResult(
                package=name,
                package_removed=removed,
                config_kept=True,
                restart_required=True,
                stages=stages,
            )
        try:
            forgotten: tuple[EntryRef, ...] = entries.cleanup_group(root, name)
        except (ExtensionError, OSError) as exc:
            stages = stages.model_copy(
                update={
                    "config": StageResult(status="failed", message=str(exc)),
                }
            )
            return UninstallResult(
                package=name,
                package_removed=True,
                config_kept=True,
                restart_required=True,
                stages=stages,
            )
        stages = stages.model_copy(update={"config": StageResult(status="succeeded")})
        return UninstallResult(
            package=name,
            package_removed=True,
            config_removed=forgotten,
            config_kept=False,
            restart_required=True,
            stages=stages,
        )
