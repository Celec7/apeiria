"""Serve the offline model catalog and its explicit refresh cache."""

import asyncio
import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import httpx
from pydantic import Field

from apeiria.files import write
from apeiria.models.catalog.data import (
    CatalogBundle,
    CatalogEntry,
    CatalogError,
    CatalogPage,
    CatalogRefreshResult,
    CatalogStatus,
    Protocol,
    SupplierPreset,
    _models_dev_entries,
)
from apeiria.models.catalog.remote import (
    SupplierModelListing,
)
from apeiria.models.catalog.remote import (
    list_supplier_models as fetch_supplier_models,
)
from apeiria.models.pricing.book import PriceBook
from apeiria.models.types import Value

if TYPE_CHECKING:
    from apeiria.models.config import SupplierConfig

MODELS_DEV_URL = "https://models.dev/experimental/v2.0/api.json"
MAX_SOURCE_BYTES = 20 * 1024 * 1024
MAX_CACHE_BYTES = 32 * 1024 * 1024
MAX_QUERY_LENGTH = 256
MAX_PAGE_SIZE = 100


class _RefreshCache(Value):
    """Store only the latest validated models.dev overlay, not user selections."""

    schema_version: Literal[1] = 1
    fetched_at: datetime
    models_dev_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    skipped_count: int = Field(ge=0)
    entries: tuple[CatalogEntry, ...] = Field(min_length=1)


def _merge_refresh(
    bundled: tuple[CatalogEntry, ...], refreshed: tuple[CatalogEntry, ...]
) -> tuple[CatalogEntry, ...]:
    """Overlay fresh directory facts while retaining curated Pi endpoints."""
    merged = {
        (entry.supplier_id, entry.model_id, entry.protocol): entry for entry in bundled
    }
    for current in refreshed:
        key = (current.supplier_id, current.model_id, current.protocol)
        previous = merged.get(key)
        if previous is None:
            merged[key] = current
            continue
        update = {
            name: value
            for name, value in current.model_dump().items()
            if name not in {"base_url", "sources"}
            and value is not None
            and value not in ((), {})
        }
        if current.base_url and "pi" not in previous.sources:
            update["base_url"] = current.base_url
        if "pi" in previous.sources and previous.base_url:
            update["base_url"] = previous.base_url
        update["sources"] = tuple(sorted(set(previous.sources) | set(current.sources)))
        merged[key] = previous.model_copy(update=update)
    return tuple(merged[key] for key in sorted(merged))


def _preserve_disappeared(
    previous: tuple[CatalogEntry, ...], current: tuple[CatalogEntry, ...]
) -> tuple[CatalogEntry, ...]:
    """Retain last-known candidates absent from a successful source refresh."""
    merged = _merge_refresh(previous, current)
    current_keys = {
        (entry.supplier_id, entry.model_id, entry.protocol) for entry in current
    }
    return tuple(
        entry.model_copy(
            update={
                "stale": (entry.supplier_id, entry.model_id, entry.protocol)
                not in current_keys
            }
        )
        for entry in merged
    )


class ModelCatalog:
    """Own offline model data and an explicitly refreshed per-instance cache."""

    def __init__(
        self,
        root: Path,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Load the packaged baseline without network access or file creation.

        Args:
            root: Project instance root containing the private data directory.
            client: Optional HTTP client owned and closed by this catalog.
            clock: Optional zero-argument UTC clock used for deterministic refreshes.
        """
        self._cache_path = root / "data/models/catalog-cache.json"
        self._client = client
        self._clock = clock or (lambda: datetime.now(UTC))
        self._refresh_lock = asyncio.Lock()
        self._cache_error: str | None = None
        self._bundle: CatalogBundle | None = None
        self._cache: _RefreshCache | None = None
        self._cache_loaded = False

    async def close(self) -> None:
        """Release the HTTP client after explicit refresh or listing requests."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def list_supplier_models(
        self,
        supplier: SupplierConfig,
        *,
        api_key: str | None = None,
    ) -> SupplierModelListing:
        """List model IDs from the supplier's configured endpoint on demand.

        Args:
            supplier: Validated endpoint and selected protocol.
            api_key: Resolved credential passed only to this request.

        Returns:
            A complete remote listing or an explicit empty, unsupported, or failed
            result. The result never mutates the catalog or configured models.
        """
        return await fetch_supplier_models(
            self._request_client(), supplier, api_key=api_key
        )

    def search(
        self,
        *,
        query: str = "",
        supplier_id: str | None = None,
        protocol: Protocol | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> CatalogPage:
        """Search the merged local directory using stable, bounded pagination."""
        if (
            len(query) > MAX_QUERY_LENGTH
            or offset < 0
            or not 1 <= limit <= MAX_PAGE_SIZE
        ):
            raise ValueError("模型目录查询或分页参数无效")
        needle = query.casefold().strip()
        matches = tuple(
            entry
            for entry in self._entries()
            if (supplier_id is None or entry.supplier_id == supplier_id)
            and (protocol is None or entry.protocol == protocol)
            and (
                not needle
                or any(
                    needle in value.casefold()
                    for value in (
                        entry.supplier_id,
                        entry.supplier_name,
                        entry.model_id,
                        entry.model_name,
                        entry.description or "",
                    )
                )
            )
        )
        return CatalogPage(
            items=tuple(
                item.model_copy(deep=True) for item in matches[offset : offset + limit]
            ),
            total=len(matches),
            offset=offset,
            limit=limit,
        )

    def lookup(
        self,
        supplier_id: str,
        model_id: str,
        protocol: Protocol,
        base_url: str,
    ) -> CatalogEntry | None:
        """Return detached metadata only for an exact provider and endpoint match."""
        endpoint = base_url.rstrip("/")
        entry = next(
            (
                item
                for item in self._entries()
                if item.supplier_id == supplier_id
                and item.model_id == model_id
                and item.protocol == protocol
                and item.base_url is not None
                and item.base_url.rstrip("/") == endpoint
            ),
            None,
        )
        return entry.model_copy(deep=True) if entry is not None else None

    def price_book(
        self,
        supplier_id: str,
        model_id: str,
        protocol: Protocol,
        base_url: str,
    ) -> PriceBook | None:
        """Return a price only for an exact supplier model and endpoint match."""
        entry = self.lookup(supplier_id, model_id, protocol, base_url)
        if entry is None or entry.pricing is None or "models.dev" not in entry.sources:
            return None
        bundle = self._load_bundle()
        self._load_cache()
        refreshed = any(
            item.supplier_id == supplier_id
            and item.model_id == model_id
            and item.protocol == protocol
            and item.pricing == entry.pricing
            for item in (self._cache.entries if self._cache else ())
        )
        source_version = (
            self._cache.models_dev_sha256
            if refreshed and self._cache
            else bundle.models_dev_sha256
        )
        return PriceBook(
            source="models.dev",
            source_version=source_version,
            currency="USD",
            pricing=entry.pricing,
            stale=entry.stale,
        )

    def presets(self, *, query: str = "") -> tuple[SupplierPreset, ...]:
        """Return provider templates that can be safely represented by one key."""
        needle = query.casefold().strip()
        if len(query) > MAX_QUERY_LENGTH:
            raise ValueError("供应商查询参数无效")
        return tuple(
            preset
            for preset in self._load_bundle().presets
            if not needle
            or any(
                needle in value.casefold()
                for value in (preset.id, preset.supplier_id, preset.name)
            )
        )

    def status(self) -> CatalogStatus:
        """Describe the current merged directory and any ignored bad cache."""
        bundle = self._load_bundle()
        self._load_cache()
        cache = self._cache
        entries = self._entries()
        return CatalogStatus(
            bundled_model_count=len(bundle.entries),
            model_count=len(entries),
            stale_model_count=sum(entry.stale for entry in entries),
            preset_count=len(bundle.presets),
            cached_at=cache.fetched_at if cache else None,
            models_dev_sha256=cache.models_dev_sha256 if cache else None,
            cache_error=self._cache_error,
        )

    async def refresh(self) -> CatalogRefreshResult:
        """Fetch, validate and atomically publish a fresh models.dev overlay.

        This method is never called during startup. On any network, parsing or disk
        failure, the last successful cache stays active and the error is sanitized.
        """
        async with self._refresh_lock:
            raw = await self._download()
            digest = hashlib.sha256(raw).hexdigest()
            try:
                payload = json.loads(raw)
                entries, skipped = _models_dev_entries(payload)
            except (
                json.JSONDecodeError,
                UnicodeDecodeError,
                TypeError,
                ValueError,
            ) as exc:
                if isinstance(exc, CatalogError):
                    raise
                raise CatalogError("invalid_source", "模型目录数据格式无效") from exc
            if not entries:
                raise CatalogError("empty_catalog", "模型目录没有可用的聊天模型")
            fetched_at = self._clock()
            previous = self._load_cache()
            cache_entries = _preserve_disappeared(
                previous.entries if previous is not None else (), entries
            )
            cache = _RefreshCache(
                fetched_at=fetched_at,
                models_dev_sha256=digest,
                skipped_count=skipped,
                entries=cache_entries,
            )
            try:
                write(
                    self._cache_path,
                    (
                        json.dumps(
                            cache.model_dump(mode="json"),
                            ensure_ascii=False,
                            sort_keys=True,
                            indent=2,
                        )
                        + "\n"
                    ).encode("utf-8"),
                    replace=True,
                )
            except OSError as exc:
                raise CatalogError(
                    "cache_write_failed", "模型目录已获取，但本地缓存未能保存"
                ) from exc
            self._cache = cache
            self._cache_loaded = True
            self._cache_error = None
            return CatalogRefreshResult(
                refreshed_at=fetched_at,
                model_count=len(entries),
                skipped_count=skipped,
                models_dev_sha256=digest,
            )

    async def _download(self) -> bytes:
        """Read a bounded models.dev response without exposing raw failures."""
        client = self._request_client()
        try:
            async with asyncio.timeout(25):
                async with client.stream(
                    "GET", MODELS_DEV_URL, follow_redirects=True
                ) as response:
                    response.raise_for_status()
                    body = bytearray()
                    too_large = False
                    async for chunk in response.aiter_bytes(65536):
                        body.extend(chunk)
                        if len(body) > MAX_SOURCE_BYTES:
                            too_large = True
                            break
                    if too_large:
                        raise CatalogError(
                            "source_too_large", "模型目录数据超出大小限制"
                        )
                    return bytes(body)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise CatalogError(
                "refresh_failed", "模型目录刷新失败，请稍后重试"
            ) from exc

    def _request_client(self) -> httpx.AsyncClient:
        """Create the shared HTTP client only for an explicit network operation."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(20),
                follow_redirects=False,
                headers={"User-Agent": "Apeiria model catalog"},
            )
        return self._client

    def _load_cache(self) -> _RefreshCache | None:
        """Load the last validated cache or keep using the bundled baseline."""
        if self._cache_loaded:
            return self._cache
        self._cache_loaded = True
        if not self._cache_path.exists():
            return None
        try:
            if self._cache_path.stat().st_size > MAX_CACHE_BYTES:
                self._cache_error = "本地目录缓存过大，当前使用内置目录"
                return None
            return _RefreshCache.model_validate_json(self._cache_path.read_bytes())
        except OSError, ValueError:
            self._cache_error = "本地目录缓存无效，当前使用内置目录"
            return None

    def _entries(self) -> tuple[CatalogEntry, ...]:
        """Merge the bundled records with the current last-good refresh overlay."""
        bundle = self._load_bundle()
        self._load_cache()
        return _merge_refresh(
            bundle.entries,
            self._cache.entries if self._cache is not None else (),
        )

    def _load_bundle(self) -> CatalogBundle:
        """Load packaged catalog values only after a catalog read is requested."""
        if self._bundle is None:
            try:
                bundle_path = files("apeiria.models").joinpath("data/catalog.json")
                self._bundle = CatalogBundle.model_validate_json(
                    bundle_path.read_bytes()
                )
            except (OSError, ValueError) as exc:
                raise CatalogError("bundle_invalid", "内置模型目录无法读取") from exc
        return self._bundle
