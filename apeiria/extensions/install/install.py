"""Coordinate one extension installation across environment, entry and config owners."""

from pathlib import Path

from apeiria.extensions.activation import entries
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.environment.extras import with_extras
from apeiria.extensions.install.mutations import Mutations
from apeiria.extensions.types import (
    EntryCandidate,
    ExtensionError,
    IndexSource,
    InstallResult,
    Kind,
    MutationResult,
    Source,
    StageResult,
)

__all__ = ["install"]


async def install(
    root: Path,
    source: Source,
    *,
    module: str | None = None,
    kind: Kind | None = None,
    variant: str | None = None,
    extras: tuple[str, ...] = (),
    enabled: bool = True,
    mutations: Mutations | None = None,
) -> InstallResult:
    """Install one source, then register one unambiguous native entry.

    Args:
        root: Application directory owning the extension project.
        source: Explicit package source.
        module: Optional native entry chosen by an internal caller or catalog.
        kind: Optional user-facing plugin or Adapter category.
        variant: Optional protocol/module suffix selected by the store.
        extras: Optional feature extras merged into an index requirement.
        enabled: Whether this install intent also registers an entry.
        mutations: Shared single-mutation gate; a local gate is used when absent.
    """
    if extras:
        if not isinstance(source, IndexSource):
            message = "只有索引来源支持可选功能"
            raise ExtensionError(message)
        source = source.model_copy(
            update={"requirement": with_extras(source.requirement, extras)}
        )
    gate = mutations or Mutations()
    async with gate.enter():
        environment = Environment(root)
        package = await environment.install(source)
        stages = MutationResult(
            environment=StageResult(status="succeeded"),
            entries=StageResult(status="skipped"),
            config=StageResult(status="skipped"),
        )
        try:
            candidates = entries.candidates(root, package.name)
        except (ExtensionError, OSError) as exc:
            stages = stages.model_copy(
                update={"entries": StageResult(status="failed", message=str(exc))}
            )
            return InstallResult(
                package=package,
                entries=(),
                selection_required=False,
                restart_required=True,
                stages=stages,
            )
        if not enabled:
            return InstallResult(
                package=package,
                entries=candidates,
                selection_required=False,
                restart_required=True,
                stages=stages,
            )
        selected = _select(candidates, module, kind=kind, variant=variant)
        if selected is None:
            if module is not None:
                stages = stages.model_copy(
                    update={
                        "entries": StageResult(
                            status="failed",
                            message="指定入口不属于该发行包",
                        )
                    }
                )
            return InstallResult(
                package=package,
                entries=candidates,
                selection_required=bool(candidates) and module is None,
                restart_required=True,
                stages=stages,
            )
        try:
            entries.enable(root, package.name, selected.kind, selected.module)
        except (ExtensionError, OSError) as exc:
            stages = stages.model_copy(
                update={
                    "entries": StageResult(status="failed", message=str(exc)),
                    "config": StageResult(status="skipped"),
                }
            )
            return InstallResult(
                package=package,
                entries=candidates,
                selection_required=False,
                restart_required=True,
                stages=stages,
            )
        stages = stages.model_copy(
            update={
                "entries": StageResult(status="succeeded"),
                "config": StageResult(status="succeeded"),
            }
        )
        return InstallResult(
            package=package,
            entries=tuple(
                item.model_copy(update={"enabled": True})
                if item.module == selected.module
                else item
                for item in candidates
            ),
            selection_required=False,
            restart_required=True,
            stages=stages,
        )


def _select(
    candidates: tuple[EntryCandidate, ...],
    module: str | None,
    *,
    kind: Kind | None = None,
    variant: str | None = None,
) -> EntryCandidate | None:
    """Choose one entry from explicit, variant or unambiguous user intent."""
    if module is not None:
        return next((item for item in candidates if item.module == module), None)
    scoped = tuple(item for item in candidates if kind is None or item.kind == kind)
    if variant is not None:
        return next(
            (
                item
                for item in scoped
                if item.module == variant or item.module.endswith(f".{variant}")
            ),
            None,
        )
    if len(scoped) == 1:
        return scoped[0]
    return None
