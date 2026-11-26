"""Own model admission, client retirement and record maintenance state."""

import asyncio
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import JsonValue
from sqlalchemy.exc import SQLAlchemyError

from apeiria.credentials import CredentialError, Credentials
from apeiria.db import DatabaseError
from apeiria.models.config import ModelSettings
from apeiria.models.generation.identity import price_book, supplier_hash
from apeiria.models.generation.transcript import resolve_compat
from apeiria.models.ledger.records import Records
from apeiria.models.protocols.factory import build_client
from apeiria.models.types import (
    GenerationRequest,
    ModelError,
    WireCompat,
)

if TYPE_CHECKING:
    from apeiria.models.catalog.service import ModelCatalog
    from apeiria.models.pricing.book import PriceBook
    from apeiria.models.protocols.base import Client


@dataclass(frozen=True, slots=True)
class ModelBinding:
    """Capture one resolved client, identity, limit and price source."""

    client: Client
    model_id: str
    config_hash: str
    max_output_tokens: int | None
    price: PriceBook | None
    retries: int
    retry_wait: float
    compat: WireCompat
    thinking_level_map: dict[str, JsonValue] | None
    provider_options: dict[str, JsonValue] | None


class CallAdmission:
    """Serialize task-scoped model admission and process shutdown."""

    def __init__(
        self,
        enabled: Callable[[], bool],
        start: Callable[[], Awaitable[None]],
    ) -> None:
        """Bind the admission predicate and asynchronous startup hook."""
        self._enabled = enabled
        self._start = start
        self._active: set[asyncio.Task] = set()
        self._active_configs: dict[asyncio.Task, str] = {}
        self._embedding_active: set[asyncio.Task] = set()
        self._idle = asyncio.Event()
        self._idle.set()
        self._closing = False

    @property
    def closing(self) -> bool:
        """Report whether shutdown has stopped new admission."""
        return self._closing

    @property
    def active_configs(self) -> set[str]:
        """Return client configuration hashes still used by active calls."""
        return set(self._active_configs.values())

    @property
    def embedding_active(self) -> bool:
        """Report whether any active call owns the embedding worker."""
        return bool(self._embedding_active)

    def current_active(self) -> bool:
        """Report whether the calling task already owns an admitted call."""
        return asyncio.current_task() in self._active

    def close(self) -> None:
        """Stop admitting new calls without cancelling active work."""
        self._closing = True

    @asynccontextmanager
    async def scope(
        self,
        config_hash: str | None,
        *,
        embedding: bool = False,
        disabled_error: str = "模型服务未启用或正在关闭",
        active_error: str = "同一任务必须先关闭当前模型调用，再开始下一次调用",
        on_exit: Callable[[], Awaitable[None]] | None = None,
    ) -> AsyncGenerator[None]:
        """Admit one call against shutdown ownership and release it once."""
        await self._start()
        if self._closing or not self._enabled():
            raise ModelError("disabled", disabled_error)
        task = asyncio.current_task()
        assert task is not None
        if task in self._active:
            raise ModelError("stream_active", active_error)
        self._active.add(task)
        if embedding:
            self._embedding_active.add(task)
        if config_hash is not None:
            self._active_configs[task] = config_hash
        self._idle.clear()
        try:
            yield
        finally:
            self._active.discard(task)
            if embedding:
                self._embedding_active.discard(task)
            self._active_configs.pop(task, None)
            if on_exit is not None:
                await on_exit()
            if not self._active:
                self._idle.set()

    async def wait_idle(self, seconds: float) -> None:
        """Wait for all admitted calls to release their resources."""
        await asyncio.wait_for(self._idle.wait(), seconds)

    async def cancel_active(self) -> None:
        """Cancel overdue active calls and join their cleanup."""
        tasks = tuple(self._active)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class ClientRegistry:
    """Create protocol clients and retire them after their last active call."""

    def __init__(self, credentials: Credentials, catalog: ModelCatalog | None) -> None:
        """Bind credentials and the optional offline model catalog."""
        self._credentials = credentials
        self._catalog = catalog
        self._clients: dict[str, Client] = {}
        self._retired: set[str] = set()
        self._lock = asyncio.Lock()

    @property
    def clients(self) -> dict[str, Client]:
        """Expose the current client map for diagnostics and tests."""
        return self._clients

    def credential(self, reference: str) -> str:
        """Read one configured credential through the registry owner."""
        return self._credentials.get(reference)

    def resolve(
        self, request: GenerationRequest, settings: ModelSettings
    ) -> ModelBinding:
        """Capture a configured endpoint and create its SDK client only on demand."""
        supplier = settings.suppliers.get(request.model.supplier)
        configured_model = (
            supplier.models.get(request.model.model) if supplier else None
        )
        if (
            supplier is None
            or configured_model is None
            or not supplier.enabled
            or not configured_model.enabled
        ):
            reason = "供应商或模型未添加、已停用，请显式选择可用模型"
            raise ModelError("unavailable", reason)
        config_hash = supplier_hash(supplier)
        client = self._clients.get(config_hash)
        if client is None:
            try:
                key = (
                    self._credentials.get(supplier.credential)
                    if supplier.credential
                    else "not-required"
                )
            except CredentialError:
                reason = "模型凭据不可用，请核对凭据库和配置引用"
                raise ModelError("credentials", reason) from None
            client = build_client(supplier, key, config_hash)
            self._clients[config_hash] = client
        price = price_book(request, supplier, configured_model, self._catalog)
        return ModelBinding(
            client=client,
            model_id=configured_model.id,
            config_hash=config_hash,
            max_output_tokens=configured_model.max_output_tokens,
            price=price,
            retries=settings.retries,
            retry_wait=settings.retry_wait,
            compat=resolve_compat(
                supplier.protocol, supplier.compat, configured_model.compat
            ),
            thinking_level_map=configured_model.thinking_level_map,
            provider_options=configured_model.provider_options,
        )

    async def retire(self, keep: set[str]) -> None:
        """Mark clients not used by the new settings as retired."""
        async with self._lock:
            self._retired.update(set(self._clients) - keep)
            self._retired.difference_update(keep)

    async def release_retired(self, active_configs: set[str]) -> None:
        """Close obsolete provider clients only after their active streams finish."""
        from nonebot.log import logger

        async with self._lock:
            for key in tuple(self._retired - active_configs):
                client = self._clients.get(key)
                if client is None:
                    self._retired.discard(key)
                    continue
                try:
                    await client.close()
                # Cleanup must not replace a settled call with a release error.
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "Retired model client release failed ({})",
                        type(exc).__name__,
                    )
                else:
                    self._clients.pop(key, None)
                    self._retired.discard(key)

    async def close_all(self) -> None:
        """Close every client during process shutdown."""
        async with self._lock:
            for client in self._clients.values():
                await client.close()
            self._clients.clear()
            self._retired.clear()


class RecordMaintenance:
    """Own record recovery and the daily retention task."""

    def __init__(
        self,
        records: Records,
        enabled: Callable[[], bool],
    ) -> None:
        """Bind the ledger and process admission predicate."""
        self._records = records
        self._enabled = enabled
        self._starting: asyncio.Task[None] | None = None
        self._maintenance: asyncio.Task[None] | None = None

    async def start(self, settings: ModelSettings) -> None:
        """Recover records once, then start bounded daily maintenance."""
        if not self._enabled():
            return
        if self._starting is None:
            self._starting = asyncio.create_task(self._recover_and_prune(settings))
        await asyncio.shield(self._starting)
        if self._enabled() and self._maintenance is None:
            self._maintenance = asyncio.create_task(self._maintain(settings))

    async def stop(self) -> None:
        """Cancel and await the daily task before Models or its database closes."""
        task = self._maintenance
        self._maintenance = None
        if task is None or task is asyncio.current_task():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def wait_started(self) -> None:
        """Join an in-flight startup recovery task."""
        if self._starting is not None:
            await asyncio.gather(self._starting, return_exceptions=True)

    async def _recover_and_prune(self, settings: ModelSettings) -> None:
        """Recover unresolved calls before applying the first retention pass."""
        await self._records.recover()
        await self.prune(settings)

    async def _maintain(self, settings: ModelSettings) -> None:
        """Prune expired detail daily while this process admits model calls."""
        while self._enabled():
            await asyncio.sleep(24 * 60 * 60)
            if self._enabled():
                await self.prune(settings)

    async def prune(self, settings: ModelSettings) -> None:
        """Apply the configured expiry to settled call details only."""
        from nonebot.log import logger

        retention_ms = settings.detail_retention_days * 24 * 60 * 60 * 1000
        cutoff_ms = time.time_ns() // 1_000_000 - retention_ms
        try:
            removed = await self._records.prune_expired(ended_before_ms=cutoff_ms)
        except DatabaseError, SQLAlchemyError:
            logger.exception("模型调用明细清理失败，将在下次维护时重试")
        else:
            if removed:
                logger.info("已清理 {} 条过期模型调用明细", removed)
