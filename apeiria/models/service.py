"""Expose model admission, generation, embedding, rerank and accounting."""

import hashlib
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from apeiria.credentials import CredentialError, Credentials
from apeiria.models.embedding.service import EmbeddingService
from apeiria.models.generation import GenerationRunner
from apeiria.models.generation.identity import supplier_hash
from apeiria.models.generation.transcript import resolve_compat
from apeiria.models.ledger import (
    CallDetail,
    CallFilters,
    CallPage,
    DailyFilters,
    DailyPage,
)
from apeiria.models.ledger.records import Records
from apeiria.models.rerank.service import run_rerank
from apeiria.models.runtime.collaborators import (
    CallAdmission,
    ClientRegistry,
    RecordMaintenance,
)
from apeiria.models.runtime.switches import SettingsSwitcher
from apeiria.models.types import (
    EmbeddingPreparation,
    EmbeddingRequest,
    EmbeddingResult,
    GenerationConfig,
    GenerationDelta,
    GenerationRequest,
    GenerationResult,
    ModelCapabilities,
    ModelError,
    ModelRef,
    RerankRequest,
    RerankResult,
    WireCompat,
)

if TYPE_CHECKING:
    from apeiria.db import DbWriteGate
    from apeiria.models.catalog.service import ModelCatalog
    from apeiria.models.config import ModelConfig, ModelSettings, SupplierConfig


class Models:
    """Provide independent model calls without loading Harness or SDKs on import."""

    def __init__(
        self,
        settings: ModelSettings,
        gate: DbWriteGate,
        credentials: Credentials,
        *,
        catalog: ModelCatalog | None = None,
        embedding_dir: Path | None = None,
    ) -> None:
        """Capture configuration and start-time admission without opening resources."""
        self._enabled = settings.enabled
        self._settings = settings.model_copy(deep=True)
        self._catalog = catalog
        self._records = Records(gate)
        self._admission = CallAdmission(lambda: self.enabled, self.start)
        self._clients = ClientRegistry(credentials, catalog)
        self._embedding = EmbeddingService(
            self._records,
            self._call_scope,
            lambda: self.enabled,
            embedding_dir,
            lambda: self._admission.embedding_active,
        )
        self._generation = GenerationRunner(self._records, self._clients)
        self._switches = SettingsSwitcher(
            self._clients,
            self._embedding,
            self._admission,
            lambda: self._settings,
            self._publish_settings,
            lambda: self._enabled,
            lambda: self._admission.closing,
            self.start,
        )
        self._maintenance = RecordMaintenance(self._records, lambda: self.enabled)

    @property
    def enabled(self) -> bool:
        """Report the admission captured when this process assembled Models."""
        return self._enabled and not self._admission.closing

    def _publish_settings(self, settings: ModelSettings) -> None:
        """Publish the immutable settings snapshot captured by new calls."""
        self._settings = settings

    async def _release_resources(self) -> None:
        """Release clients and workers that are no longer referenced by active calls."""
        await self._clients.release_retired(self._admission.active_configs)
        await self._embedding.release_if_retired()

    def _configured_model(
        self, reference: ModelRef
    ) -> tuple[SupplierConfig, ModelConfig]:
        """Resolve one configured model or fail without creating a client."""
        supplier = self._settings.suppliers.get(reference.supplier)
        model = supplier.models.get(reference.model) if supplier else None
        if supplier is None or model is None:
            reason = "供应商或模型未添加，请显式选择已配置模型"
            raise ModelError("unavailable", reason)
        return supplier, model

    def capabilities(self, reference: ModelRef) -> ModelCapabilities:
        """Read bounded model metadata without credentials, clients or network I/O.

        Explicit configuration overrides matching offline catalog metadata. Missing
        metadata stays unknown; this read neither enables nor tests generation.
        """
        supplier, model = self._configured_model(reference)
        entry = (
            self._catalog.lookup(
                reference.supplier, model.id, supplier.protocol, supplier.base_url
            )
            if self._catalog is not None
            else None
        )
        fields = {"input_modalities", "context_window", "max_output_tokens"}
        inherited = entry.model_dump(include=fields) if entry else {}
        inherited["input_modalities"] = inherited.get("input_modalities") or None
        return ModelCapabilities.model_validate(
            {
                **inherited,
                **model.model_dump(include=fields, exclude_none=True),
                "catalog_stale": entry.stale if entry else None,
            }
        )

    def compat(self, reference: ModelRef) -> WireCompat:
        """Resolve configured wire compatibility without creating a client."""
        supplier, model = self._configured_model(reference)
        return resolve_compat(supplier.protocol, supplier.compat, model.compat)

    def generation_config(self, reference: ModelRef) -> GenerationConfig:
        """Return protocol, defaults and identity for one configured model."""
        supplier, model = self._configured_model(reference)
        compat = resolve_compat(supplier.protocol, supplier.compat, model.compat)
        identity = hashlib.sha256(
            json.dumps(
                {
                    "protocol": supplier.protocol,
                    "model_id": model.id,
                    "compat": compat.model_dump(mode="json"),
                    "thinking_level_map": model.thinking_level_map,
                    "provider_options": model.provider_options,
                    "reasoning_level": model.reasoning_level,
                    "cache_retention": model.cache_retention,
                },
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        return GenerationConfig(
            protocol=supplier.protocol,
            model_id=model.id,
            reasoning_level=model.reasoning_level,
            cache_retention=model.cache_retention,
            identity=identity,
        )

    @property
    def embedding_model(self) -> str | None:
        """Return the currently enabled local embedding selection, if any."""
        return self._embedding.selected(self._settings)

    @property
    def rerank_model(self) -> ModelRef | None:
        """Return the enabled remote rerank selection, if configured."""
        settings = self._settings
        if not self.enabled or not settings.rerank.enabled:
            return None
        return settings.rerank.model

    def settings_snapshot(self) -> ModelSettings:
        """Return a detached copy of the settings currently published to calls."""
        return self._settings.model_copy(deep=True)

    async def start(self) -> None:
        """Recover and prune records only when this process admitted model calls."""
        await self._maintenance.start(self._settings)

    @asynccontextmanager
    async def _call_scope(
        self,
        config_hash: str | None,
        *,
        embedding: bool = False,
        disabled_error: str = "模型服务未启用或正在关闭",
        active_error: str = "同一任务必须先关闭当前模型调用，再开始下一次调用",
    ) -> AsyncGenerator[None]:
        """Admit one call against shutdown ownership and release it once."""
        async with self._admission.scope(
            config_hash,
            embedding=embedding,
            disabled_error=disabled_error,
            active_error=active_error,
            on_exit=self._release_resources,
        ):
            yield

    @asynccontextmanager
    async def stream(
        self, request: GenerationRequest
    ) -> AsyncGenerator[AsyncIterator[GenerationDelta | GenerationResult]]:
        """Own a call stream until completion, cancellation or early consumer exit.

        Fragments are provisional. A Result follows reliable accounting settlement;
        RecordError preserves assembled output when settlement cannot be saved.
        Exiting the context early closes the upstream and settles cancellation.
        """
        if not self.enabled:
            reason = "模型服务未启用或正在关闭"
            raise ModelError("disabled", reason)
        request = request.model_copy(deep=True)
        settings = self._settings
        supplier = settings.suppliers.get(request.model.supplier)
        async with self._call_scope(
            supplier_hash(supplier) if supplier is not None else None,
            active_error="同一任务必须先关闭当前模型流，再开始下一次调用",
        ):
            events = self._generation.events(request, settings)
            try:
                yield events
            finally:
                await events.aclose()

    async def apply_settings(self, settings: ModelSettings) -> None:
        """Apply validated configuration to new calls and retain active snapshots."""
        await self._switches.apply(settings)

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        """Collect the same stream path without exposing provisional fragments."""
        result = None
        async with self.stream(request) as events:
            async for event in events:
                if isinstance(event, GenerationResult):
                    result = event
        assert result is not None
        return result

    async def prepare_embedding(self) -> EmbeddingPreparation:
        """Explicitly download and probe the selected local model in its worker."""
        settings = self._settings
        return await self._embedding.prepare_embedding(settings)

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        """Encode one bounded batch and return only after Call and Attempt settle."""
        settings = self._settings
        return await self._embedding.embed(settings, request)

    async def rerank(self, request: RerankRequest) -> RerankResult:
        """Rank one bounded candidate batch through the selected remote provider."""
        settings = self._settings
        selected = settings.rerank.model
        if (
            not self.enabled
            or not settings.rerank.enabled
            or selected is None
            or request.model != selected
        ):
            message = "Rerank 未启用或请求未选择当前配置的模型"
            raise ModelError("disabled", message)
        supplier = settings.suppliers.get(selected.supplier)
        configured_model = supplier.models.get(selected.model) if supplier else None
        if (
            supplier is None
            or configured_model is None
            or not supplier.enabled
            or not configured_model.enabled
            or supplier.rerank_endpoint is None
        ):
            message = "Rerank 供应商、模型或兼容端点不可用"
            raise ModelError("unavailable", message)
        try:
            key = (
                self._clients.credential(supplier.credential)
                if supplier.credential
                else None
            )
        except CredentialError:
            message = "模型凭据不可用，请核对凭据库和配置引用"
            raise ModelError("credentials", message) from None
        config_hash = hashlib.sha256(
            f"{supplier_hash(supplier)}:{supplier.rerank_endpoint}:cohere-v2".encode()
        ).hexdigest()
        async with self._call_scope(
            config_hash,
            active_error="同一任务必须先结束当前模型调用，再开始 Rerank",
        ):
            return await run_rerank(
                self._records,
                request.model_copy(deep=True),
                configured_model.id,
                supplier.rerank_endpoint,
                key,
                config_hash,
            )

    async def calls(self, filters: CallFilters = CallFilters()) -> CallPage:
        """Read bounded call summaries from the retained model ledger."""
        return await self._records.list_calls(filters)

    async def call(self, identity: str) -> CallDetail | None:
        """Read one settled call and its ordered supplier attempts."""
        return await self._records.detail(identity)

    async def daily(self, filters: DailyFilters) -> DailyPage:
        """Read retained daily usage and cost aggregates."""
        return await self._records.daily(filters)

    async def close(self) -> None:
        """Stop admission, drain calls and cancel overdue consumers before release."""
        if self._admission.current_active():
            reason = "请先退出当前模型流，再关闭模型服务"
            raise ModelError("stream_active", reason)
        self._admission.close()
        try:
            await self._switches.drain()
            await self._maintenance.wait_started()
            await self._stop_maintenance()
            try:
                await self._admission.wait_idle(self._settings.shutdown_timeout)
            except TimeoutError:
                await self._admission.cancel_active()
        finally:
            await self._embedding.close_worker()
            await self._clients.close_all()

    async def _stop_maintenance(self) -> None:
        """Stop the daily maintenance task before database release."""
        await self._maintenance.stop()
