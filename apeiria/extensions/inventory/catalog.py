"""Read official listings and PyPI candidates without importing extensions."""

import asyncio
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field, field_validator

from apeiria.extensions.environment.extras import feature_extras
from apeiria.extensions.inventory.inventory import Package
from apeiria.extensions.inventory.naming import MODULE_PATTERN, canonical_name
from apeiria.extensions.inventory.versions import (
    Update,
    Versions,
    available,
    parse,
    unavailable,
)
from apeiria.extensions.types import ExtensionError, Kind
from apeiria.files import write

__all__ = ["Catalog", "Item", "Kind", "Page"]

MAX_BYTES = 8 * 1024 * 1024
MAX_AGE = 15 * 60


class Item(BaseModel):
    """Describe one distribution and its explicitly published native import name."""

    model_config = ConfigDict(frozen=True)
    kind: Kind
    name: str = Field(min_length=1, max_length=256)
    package: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=256)
    module: str = Field(pattern=MODULE_PATTERN, max_length=256)
    description: str = Field(default="", max_length=4096)
    author: str = Field(default="", max_length=256)
    homepage: str | None = None
    version: str | None = Field(default=None, max_length=128)
    tags: tuple[str, ...] = Field(default=(), max_length=64)
    supported_adapters: tuple[str, ...] | None = None
    official: bool | None = None
    valid: bool | None = None
    skip_test: bool = False
    updated_at: datetime | None = None

    @field_validator("updated_at", mode="before")
    @classmethod
    def publish_time(cls, value: Any) -> datetime | None:
        """Keep valid registry timestamps and ignore malformed optional values."""
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)

    @field_validator("homepage", mode="before")
    @classmethod
    def web_link(cls, value: Any) -> str | None:
        """Expose HTTP documentation links without accepting script or login URLs."""
        if not isinstance(value, str) or len(value) > 2048:  # noqa: PLR2004
            return None
        try:
            url = urlsplit(value)
            if (
                url.scheme in {"http", "https"}
                and url.hostname
                and url.username is None
                and url.password is None
            ):
                return value
        except ValueError:
            return None
        return None


class Snapshot(BaseModel):
    """Retain a validated listing independently of network and environment state."""

    model_config = ConfigDict(frozen=True)
    fetched_at: float = Field(ge=0, allow_inf_nan=False)
    source: str
    items: tuple[Item, ...]
    skipped: int = Field(default=0, ge=0)


class Page(BaseModel):
    """Return one search page with explicit cache age and refresh failure evidence."""

    model_config = ConfigDict(frozen=True)
    items: tuple[Item, ...]
    total: int
    offset: int
    fetched_at: float
    source: str
    stale: bool
    error: str | None = None
    skipped: int = 0


class Catalog:
    """Own an HTTP client and independent, validated plugin and Adapter caches."""

    def __init__(
        self,
        root: Path,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind listing storage and take ownership of the optional supplied client."""
        self._directory = root / "data/cache/extensions"
        self._client = (
            client
            if client is not None
            else httpx.AsyncClient(
                timeout=5, follow_redirects=True, headers={"User-Agent": "Apeiria"}
            )
        )
        self._clock = clock
        self._cached: dict[Kind, Snapshot | None] = {}
        self._locks = {kind: asyncio.Lock() for kind in ("plugin", "adapter")}
        self._versions = asyncio.Semaphore(4)

    async def close(self) -> None:
        """Release the owned client after all native HTTP requests have drained."""
        await self._client.aclose()

    async def _pypi_payload(self, package: str, *, failure: str) -> bytes:
        """Read one bounded PyPI JSON document after validating its name."""
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", package) is None:
            raise ExtensionError("发行包名称无效")
        url = f"https://pypi.org/pypi/{package}/json"
        try:
            async with (
                self._versions,
                asyncio.timeout(15),
                self._client.stream("GET", url) as response,
            ):
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes(65536):
                    content.extend(chunk)
                    if len(content) > MAX_BYTES:
                        reason = "PyPI 响应超出大小限制"
                        raise ExtensionError(reason)
                return bytes(content)
        except (httpx.HTTPError, TimeoutError, ValueError) as exc:
            if isinstance(exc, ExtensionError):
                raise
            raise ExtensionError(failure) from exc

    async def versions(self, package: Package) -> Versions:
        """Fetch PyPI history only on an explicit eligible-package request."""
        if reason := unavailable(package):
            raise ExtensionError(reason)
        failure = "PyPI 版本查询失败，请稍后手动重试"
        try:
            payload = await self._pypi_payload(package.name, failure=failure)
            return parse(package.name, payload, self._clock())
        except ExtensionError:
            raise
        except ValueError as exc:
            raise ExtensionError(failure) from exc

    async def extras(self, package: str) -> tuple[str, ...]:
        """Read optional feature names from public package metadata.

        Args:
            package: Index distribution name selected in the store.
        """
        failure = "可选功能信息查询失败"
        try:
            payload = await self._pypi_payload(package, failure=failure)
            return feature_extras(_extra_names(payload))
        except ExtensionError:
            raise
        except ValueError as exc:
            raise ExtensionError(failure) from exc

    async def check(self, packages: tuple[Package, ...]) -> tuple[Update, ...]:
        """Check direct packages independently without installing or changing locks."""

        async def inspect(package: Package) -> Update:
            """Keep one failed lookup distinct from a successful no-update result."""
            if reason := unavailable(package):
                return Update(
                    name=package.name,
                    current=package.version,
                    status="unavailable",
                    error=reason,
                )
            try:
                return available(package, await self.versions(package))
            except ExtensionError as exc:
                return Update(
                    name=package.name,
                    current=package.version,
                    status="failed",
                    error=str(exc),
                )

        return tuple(
            await asyncio.gather(
                *(inspect(item) for item in packages if item.requirement is not None)
            )
        )

    async def search(
        self,
        kind: Kind,
        *,
        query: str = "",
        offset: int = 0,
        limit: int = 20,
        refresh: bool = False,
    ) -> Page:
        """Search metadata with bounded refresh and explicit stale fallback."""
        if offset < 0 or not 1 <= limit <= 100 or len(query) > 256:  # noqa: PLR2004
            reason = "商店查询或分页参数无效"
            raise ExtensionError(reason)
        before = self._load(kind)
        error = None
        refresh_failed = False
        try:
            async with asyncio.timeout(15), self._locks[kind]:
                snapshot = self._cached[kind]
                if (
                    snapshot is None
                    or not self._fresh(snapshot)
                    or (refresh and snapshot is before)
                ):
                    snapshot = await self._download(kind)
                    self._cached[kind] = snapshot
                    try:
                        write(
                            self._path(kind),
                            snapshot.model_dump_json().encode(),
                            replace=True,
                        )
                    except OSError:
                        logger.exception("NoneBot catalog cache could not be saved")
                        error = "商店已更新，但本地缓存保存失败"
        except (ExtensionError, TimeoutError) as exc:
            snapshot = self._cached[kind]
            if snapshot is None:
                reason = (
                    "NoneBot 商店暂不可用，且没有有效缓存；可稍后刷新或手动预览安装"
                )
                raise ExtensionError(reason) from exc
            refresh_failed = True
            error = "刷新商店失败，正在使用上次保留的缓存"
            logger.warning("NoneBot {} catalog refresh failed: {}", kind, exc)
        matches = tuple(item for item in snapshot.items if _matches(item, query))
        return Page(
            items=matches[offset : offset + limit],
            total=len(matches),
            offset=offset,
            fetched_at=snapshot.fetched_at,
            source=snapshot.source,
            stale=not self._fresh(snapshot) or refresh_failed,
            error=error,
            skipped=snapshot.skipped,
        )

    def _fresh(self, snapshot: Snapshot) -> bool:
        """Treat future timestamps and expired files as requiring refresh."""
        return 0 <= self._clock() - snapshot.fetched_at < MAX_AGE

    def _path(self, kind: Kind) -> Path:
        """Resolve one fixed cache file without accepting user-controlled URLs."""
        return self._directory / f"{kind}s.json"

    def _load(self, kind: Kind) -> Snapshot | None:
        """Read the last complete cached snapshot once per application instance."""
        if kind not in self._cached:
            snapshot = None
            path = self._path(kind)
            try:
                snapshot = Snapshot.model_validate_json(path.read_bytes())
                if any(item.kind != kind for item in snapshot.items):
                    raise ValueError  # noqa: TRY301
            except FileNotFoundError:
                pass
            except OSError, ValueError:
                snapshot = None
                logger.warning(
                    "NoneBot catalog cache is unavailable or invalid: {}", path
                )
            self._cached[kind] = snapshot
        return self._cached[kind]

    async def _download(self, kind: Kind) -> Snapshot:
        """Try the official registry and its official GitHub results branch."""
        for base in (
            "https://registry.nonebot.dev",
            "https://raw.githubusercontent.com/nonebot/registry/results",
        ):
            url = f"{base}/{kind}s.json"
            try:
                async with self._client.stream("GET", url) as response:
                    response.raise_for_status()
                    content = bytearray()
                    async for chunk in response.aiter_bytes(65536):
                        content.extend(chunk)
                        if len(content) > MAX_BYTES:
                            reason = "商店响应超出大小限制"
                            raise ExtensionError(reason)  # noqa: TRY301 - try the next official source.
                return _parse(kind, bytes(content), self._clock(), url)
            except httpx.HTTPError, ExtensionError, ValueError:
                continue
        reason = "无法读取有效的官方商店数据"
        raise ExtensionError(reason)


def _extra_names(content: bytes) -> tuple[str, ...]:
    """Read declared or conditionally referenced extras from PyPI metadata."""
    import json

    from packaging.requirements import InvalidRequirement, Requirement

    data = json.loads(content)
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        return ()
    declared = info.get("provides_extra")
    if isinstance(declared, list):
        return tuple(item for item in declared if isinstance(item, str))
    names: set[str] = set()
    requirements = info.get("requires_dist")
    if isinstance(requirements, list):
        for value in requirements:
            if not isinstance(value, str):
                continue
            try:
                names.update(Requirement(value).extras)
            except InvalidRequirement:
                continue
    return tuple(sorted(names))


def _matches(item: Item, query: str) -> bool:
    """Match every search word against plain metadata without executing regexes."""
    text = " ".join(
        (
            item.name,
            item.package,
            item.module,
            item.description,
            item.author,
            *item.tags,
        )
    ).casefold()
    return all(word in text for word in query.casefold().split())


def _parse(kind: Kind, content: bytes, fetched_at: float, source: str) -> Snapshot:
    """Validate identities independently and never replace a cache with broken data.

    Upstream listing order is retained because the official store ranks by that
    order; explicit projections apply their own sorting.
    """
    import json

    data = json.loads(content)
    if not isinstance(data, list):
        reason = "商店列表格式无效"
        raise ExtensionError(reason)
    items: dict[tuple[str, str], Item] = {}
    skipped = 0
    for raw in data:
        try:
            item = Item.model_validate(
                {
                    "kind": kind,
                    "name": raw["name"],
                    "package": canonical_name(raw["project_link"]),
                    "module": raw["module_name"],
                    "description": raw.get("desc", ""),
                    "author": raw.get("author", ""),
                    "homepage": raw.get("homepage"),
                    "version": raw.get("version") or None,
                    "tags": tuple(tag["label"] for tag in raw.get("tags", [])),
                    "supported_adapters": raw.get("supported_adapters"),
                    "official": raw.get("is_official"),
                    "valid": raw.get("valid"),
                    "skip_test": raw.get("skip_test", False),
                    "updated_at": raw.get("time"),
                }
            )
            key = item.package, item.module
            if key in items:
                raise ValueError  # noqa: TRY301
            items[key] = item
        except ValueError, TypeError, KeyError, AttributeError:
            skipped += 1
    if data and not items:
        reason = "商店未返回可识别的条目"
        raise ExtensionError(reason)
    return Snapshot(
        fetched_at=fetched_at,
        source=source,
        items=tuple(items.values()),
        skipped=skipped,
    )
