"""Expose user-facing plugin, Adapter and store operations."""

import re
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated, Literal, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from apeiria.extensions import ExtensionError
from apeiria.extensions.activation import entries
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.catalog import Item
from apeiria.extensions.inventory.dependencies import (
    application_distributions,
    dependency_owners,
)
from apeiria.extensions.inventory.inventory import packages
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.inventory.updates import check_updates
from apeiria.extensions.service import Extensions
from apeiria.extensions.status.state import extension_state
from apeiria.extensions.status.views import extension_views
from apeiria.extensions.types import (
    EntryCandidate,
    EntryRef,
    ExtensionState,
    ExtensionVariant,
    ExtensionView,
    JobView,
    Kind,
    RequirementChange,
    Source,
    StoreItem,
    StorePage,
    StoreVariant,
    UpdateResult,
    UpdateView,
)
from apeiria.web.deps import (
    CatalogDep,
    ExtensionsDep,
    JobsDep,
    RootDep,
)
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/extensions", dependencies=[Depends(administrator)])

Category = Literal["plugins", "adapters"]
KIND: dict[str, Kind] = {"plugins": "plugin", "adapters": "adapter"}


class InstallIntent(BaseModel):
    """Install one user-visible extension intent without module plumbing."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["plugin", "adapter"]
    source: Source
    extras: tuple[str, ...] = ()
    variant: str | None = Field(default=None, max_length=256)
    enabled: bool = True


class EnableChange(BaseModel):
    """Change one extension's startup intent."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool
    variant: str | None = Field(default=None, max_length=256)


class EntrySelection(BaseModel):
    """Bind one discovered entry to an installed but unconfigured package."""

    model_config = ConfigDict(extra="forbid")
    kind: Kind
    module: str = Field(min_length=1, max_length=256)
    enabled: bool = True


class AdoptIntent(BaseModel):
    """Register one application-environment entry without owning its package."""

    model_config = ConfigDict(extra="forbid")
    variant: str | None = Field(default=None, max_length=256)
    enabled: bool = True


class ExtrasChange(BaseModel):
    """Replace the selected feature extras with an explicit set."""

    model_config = ConfigDict(extra="forbid")
    extras: tuple[str, ...] = ()


class SourceChange(BaseModel):
    """Replace one package source while retaining its identity."""

    model_config = ConfigDict(extra="forbid")
    source: Source


class VersionChange(BaseModel):
    """Choose an exact version, a Git revision, or remove the current pin."""

    model_config = ConfigDict(extra="forbid")
    version: str | None = Field(default=None, min_length=1, max_length=128)
    revision: str | None = Field(default=None, min_length=1, max_length=256)
    follow: bool = False


@router.get("/plugins")
def plugins(root: RootDep) -> tuple[ExtensionView, ...]:
    """Read installed plugins without dependencies or Adapter noise."""
    return _views(root, "plugin")


@router.get("/adapters")
def adapters(root: RootDep) -> tuple[ExtensionView, ...]:
    """Read installed Adapters without dependencies or plugin noise."""
    return _views(root, "adapter")


@router.get("/status")
def status(root: RootDep) -> ExtensionState:
    """Read environment and package facts together."""
    try:
        return extension_state(root)
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/store")
async def store(  # noqa: PLR0913 - explicit bounded query contract.
    store: CatalogDep,
    root: RootDep,
    *,
    kind: Literal["plugin", "adapter"] = "plugin",
    query: Annotated[str, Query(max_length=256)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    sort: Literal["default", "dictionary", "updated"] = "default",
    installed_first: bool = False,
    refresh: bool = False,
) -> StorePage:
    """Search official store records grouped by installable extension."""
    try:
        first = await store.search(
            kind, query=query, offset=0, limit=100, refresh=refresh
        )
        items = list(first.items)
        for start in range(100, first.total, 100):
            page = await store.search(kind, query=query, offset=start, limit=100)
            items.extend(page.items)
    except ExtensionError as exc:
        raise HTTPException(503, str(exc)) from exc
    views = _view_index(root, kind)
    context = _package_context(root)
    groups = _groups(items, kind, context, views)
    if sort == "updated":
        groups = tuple(
            sorted(
                groups,
                key=lambda item: (
                    item.updated_at.timestamp()
                    if item.updated_at is not None
                    else float("-inf")
                ),
                reverse=True,
            )
        )
    elif sort == "dictionary":
        groups = tuple(sorted(groups, key=lambda item: item.name.casefold()))
    if installed_first:
        groups = tuple(sorted(groups, key=lambda item: not item.installed))
    return StorePage(
        items=groups[offset : offset + limit],
        total=len(groups),
        offset=offset,
        limit=limit,
    )


@router.get("/catalog/{package}/extras")
async def catalog_extras(package: str, store: CatalogDep) -> tuple[str, ...]:
    """Read feature extras for one index package before installation."""
    try:
        return await store.extras(package)
    except ExtensionError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/install", status_code=202)
async def install_extension(
    body: InstallIntent,
    jobs: JobsDep,
    extensions: ExtensionsDep,
) -> JobView:
    """Admit one plugin or Adapter install and resolve its entry internally."""
    try:
        return jobs.submit(
            "install",
            lambda: extensions.install(
                body.source,
                kind=body.kind,
                variant=body.variant,
                extras=body.extras,
                enabled=body.enabled,
            ),
        )
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.put("/{category}/{name}/enabled")
def change_enabled(
    category: Category,
    name: str,
    body: EnableChange,
    root: RootDep,
) -> EntryRef:
    """Enable or disable one configured entry without exposing its module."""
    view, variant = _view_entry(root, category, name, body.variant)
    if view.origin == "dependency":
        raise HTTPException(409, "依赖包只支持配置，不能独立启停")
    try:
        return entries.set_enabled(
            root,
            variant.id,
            view.kind,
            enabled=body.enabled,
        )
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{category}/{name}/select")
def select_entry(
    category: Category,
    name: str,
    body: EntrySelection,
    root: RootDep,
) -> EntryRef:
    """Bind one discovered entry after a multi-entry installation."""
    if KIND[category] != body.kind:
        raise HTTPException(409, "入口类型与所选扩展不一致")
    try:
        candidates = entries.candidates(root, name)
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc
    if not any(
        item.kind == body.kind and item.module == body.module for item in candidates
    ):
        raise HTTPException(409, "所选入口不属于该发行包")
    try:
        return entries.enable(
            root,
            name,
            body.kind,
            body.module,
            enabled=body.enabled,
        )
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{category}/{name}/adopt")
def adopt_extension(
    category: Category,
    name: str,
    body: AdoptIntent,
    root: RootDep,
) -> EntryRef:
    """Register one application-environment entry without touching its package."""
    kind = KIND[category]
    candidates = tuple(
        item for item in entries.application_candidates(root, name) if item.kind == kind
    )
    selected = _select_candidate(candidates, body.variant)
    try:
        return entries.adopt(root, name, kind, selected.module, enabled=body.enabled)
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.put("/{category}/{name}/extras", status_code=202)
async def change_extras(
    category: Category,
    name: str,
    body: ExtrasChange,
    root: RootDep,
    jobs: JobsDep,
    extensions: ExtensionsDep,
) -> JobView:
    """Apply one explicit extras set to a direct index extension."""
    _require_category(root, category, name)
    try:
        return jobs.submit(
            "switch",
            lambda: extensions.set_requirement(name, extras=body.extras),
        )
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{category}/{name}/update", status_code=202)
async def update_extension(
    category: Category,
    name: str,
    root: RootDep,
    jobs: JobsDep,
    extensions: ExtensionsDep,
) -> JobView:
    """Update one extension within its current source and constraints."""
    _require_category(root, category, name)
    try:
        return jobs.submit("update", lambda: extensions.update(name))
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/{category}/{name}", status_code=202)
async def remove_extension(
    category: Category,
    name: str,
    root: RootDep,
    jobs: JobsDep,
    extensions: ExtensionsDep,
    *,
    keep_config: bool = False,
) -> JobView:
    """Remove one direct extension and optionally retain its grouped config."""
    _require_category(root, category, name)
    try:
        return jobs.submit(
            "uninstall",
            lambda: extensions.uninstall(name, keep_config=keep_config),
        )
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.put("/{category}/{name}/version", status_code=202)
async def switch_version(
    category: Category,
    name: str,
    body: VersionChange,
    root: RootDep,
    jobs: JobsDep,
    extensions: ExtensionsDep,
) -> JobView:
    """Admit an exact version, Git revision or follow-latest switch."""
    _require_category(root, category, name)
    try:
        job = _version_job(name, body, extensions)
        return jobs.submit("switch", job)
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.put("/{category}/{name}/requirement", status_code=202)
async def change_requirement(
    category: Category,
    name: str,
    body: RequirementChange,
    root: RootDep,
    jobs: JobsDep,
    extensions: ExtensionsDep,
) -> JobView:
    """Admit an edit of one index requirement's range or extras."""
    _require_category(root, category, name)
    try:
        return jobs.submit(
            "switch",
            lambda: extensions.set_requirement(
                name,
                specifier=body.specifier,
                extras=body.extras,
            ),
        )
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{category}/{name}/source", status_code=202)
async def change_source(
    category: Category,
    name: str,
    body: SourceChange,
    root: RootDep,
    jobs: JobsDep,
    extensions: ExtensionsDep,
) -> JobView:
    """Admit a source replacement while preserving package identity."""
    _require_category(root, category, name)
    try:
        return jobs.submit(
            "switch",
            lambda: extensions.set_source(name, body.source),
        )
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/updates")
async def updates(store: CatalogDep, root: RootDep) -> tuple[UpdateView, ...]:
    """Check direct installed packages against PyPI or GitHub."""
    try:
        return await check_updates(root, catalog=store)
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/jobs/{job_id}")
def job(job_id: str, jobs: JobsDep) -> JobView:
    """Read one transient job without replaying its effects."""
    try:
        return jobs.get(job_id)
    except ExtensionError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/jobs/{job_id}/logs")
def job_logs(job_id: str, jobs: JobsDep) -> tuple[str, ...]:
    """Read the bounded execution messages for one job."""
    try:
        return jobs.logs(job_id)
    except ExtensionError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, jobs: JobsDep) -> JobView:
    """Request best-effort cancellation without claiming a rollback."""
    try:
        return jobs.cancel(job_id)
    except ExtensionError as exc:
        raise HTTPException(404, str(exc)) from exc


def _views(root: Path, kind: Kind) -> tuple[ExtensionView, ...]:
    """Read one typed extension projection and translate owner failures."""
    try:
        return extension_views(root, kind)
    except (ExtensionError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


def _require_category(root: Path, category: Category, name: str) -> None:
    """Reject a path category that does not match the installed extension."""
    state = extension_state(root)
    for package in state.packages:
        if canonical_name(package.name) != canonical_name(name):
            continue
        if any(item.kind == KIND[category] for item in package.entries):
            return
        raise HTTPException(404, "扩展类型不匹配")
    raise HTTPException(404, "扩展不存在")


def _select_candidate(
    candidates: tuple[EntryCandidate, ...], variant: str | None
) -> EntryCandidate:
    """Choose one static entry from an explicit variant or a unique candidate."""
    if variant is not None:
        selected = next(
            (
                item
                for item in candidates
                if item.module == variant or item.module.endswith(f".{variant}")
            ),
            None,
        )
        if selected is None:
            raise HTTPException(404, "入口变体不存在")
        return selected
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise HTTPException(404, "没有可登记的入口")
    raise HTTPException(409, "该扩展包含多个入口，请指定变体")


def _view_entry(
    root: Path, category: Category, name: str, variant: str | None
) -> tuple[ExtensionView, ExtensionVariant]:
    """Select one configured entry by the user-facing extension projection."""
    key = canonical_name(name)
    view = next(
        (
            item
            for item in extension_views(root, KIND[category])
            if canonical_name(item.id) == key
        ),
        None,
    )
    if view is None:
        raise HTTPException(404, "扩展不存在")
    if variant is not None:
        selected = next(
            (
                item
                for item in view.variants
                if item.id == variant or item.id.endswith(f".{variant}")
            ),
            None,
        )
        if selected is None:
            raise HTTPException(404, "扩展变体不存在")
        return view, selected
    if len(view.variants) == 1:
        return view, view.variants[0]
    raise HTTPException(409, "该扩展包含多个变体，请指定协议")


def _version_job(
    name: str,
    body: VersionChange,
    extensions: Extensions,
) -> Callable[[], Awaitable[UpdateResult]]:
    """Translate one version selector into a single owner operation."""
    if body.follow:
        return lambda: extensions.follow(name)
    if body.version is not None and body.revision is None:
        version = body.version
        return lambda: extensions.set_version(name, version)
    if body.revision is not None and body.version is None:
        revision = body.revision
        return lambda: extensions.set_revision(name, revision)
    raise ExtensionError("请选择版本、引用或跟随最新中的一项")


class _PackageContext(NamedTuple):
    """Retain package ownership facts shared by one store page."""

    managed: set[str]
    environment: set[str]
    application: set[str]
    dependencies: dict[str, tuple[str, ...]]


def _view_index(root: Path, kind: Kind) -> dict[str, ExtensionView]:
    """Read one configured extension projection keyed by canonical package name."""
    try:
        return {canonical_name(view.id): view for view in extension_views(root, kind)}
    except ExtensionError, OSError:
        return {}


def _package_context(root: Path) -> _PackageContext:
    """Read extension and application package facts as separate ownership sets."""
    environment = packages(Environment(root))
    installed = {
        canonical_name(item.name) for item in environment if item.version is not None
    }
    managed = {
        canonical_name(item.name)
        for item in environment
        if item.requirement is not None and item.version is not None
    }
    application = application_distributions()
    return _PackageContext(
        managed=managed,
        environment=installed,
        application=set(application),
        dependencies=dependency_owners(application.values()),
    )


def _groups(
    items: Sequence[Item],
    kind: Kind,
    context: _PackageContext,
    views: dict[str, ExtensionView],
) -> tuple[StoreItem, ...]:
    """Merge registry rows by package and expose an explicit lifecycle action."""
    grouped: dict[str, list] = {}
    for item in items:
        grouped.setdefault(item.package, []).append(item)
    result = []
    for package, rows in grouped.items():
        name = _group_name(rows)
        key = canonical_name(package)
        view = views.get(key)
        if view is not None:
            origin = (
                "managed" if view.origin in {"extension", "builtin"} else view.origin
            )
            action = "dependency" if view.origin == "dependency" else "open"
            installed = True
            enabled = view.enabled
            runtime = view.runtime
        elif key in context.managed:
            origin, action, installed, enabled, runtime = (
                "managed",
                "none",
                True,
                False,
                None,
            )
        elif key in context.application:
            origin = "dependency" if key in context.dependencies else "application"
            action = "dependency" if origin == "dependency" else "adopt"
            installed, enabled, runtime = True, False, None
        elif key in context.environment:
            origin, action, installed, enabled, runtime = (
                "dependency",
                "dependency",
                True,
                False,
                None,
            )
        else:
            origin, action, installed, enabled, runtime = (
                "absent",
                "install",
                False,
                False,
                None,
            )
        result.append(
            StoreItem(
                id=package,
                kind=kind,
                name=name,
                description=rows[0].description,
                author=next((row.author for row in rows if row.author), ""),
                homepage=next((row.homepage for row in rows if row.homepage), None),
                version=(
                    view.version
                    if view is not None and view.version is not None
                    else next((row.version for row in rows if row.version), None)
                ),
                tags=tuple(dict.fromkeys(tag for row in rows for tag in row.tags)),
                official=any(row.official for row in rows)
                if any(row.official is not None for row in rows)
                else None,
                supported_adapters=_supported(rows),
                variants=tuple(
                    StoreVariant(
                        id=row.module,
                        label=_variant_label(row.name, name),
                    )
                    for row in rows
                ),
                installed=installed,
                enabled=enabled,
                origin=origin,
                action=action,
                runtime=runtime,
                updated_at=max(
                    (row.updated_at for row in rows if row.updated_at),
                    default=None,
                ),
            )
        )
    return tuple(result)


def _group_name(rows: Sequence[Item]) -> str:
    """Remove protocol suffixes from historical duplicate store records."""
    return re.sub(r"\s+V\d+$", "", rows[0].name).strip()


def _variant_label(value: str, group: str) -> str:
    """Return a short user-facing label for one store variant."""
    return value.removeprefix(group).strip() or value


def _supported(rows: Sequence[Item]) -> tuple[str, ...] | None:
    """Union supported Adapter declarations without losing absence."""
    values = {adapter for row in rows for adapter in (row.supported_adapters or ())}
    return tuple(sorted(values)) if values else None
