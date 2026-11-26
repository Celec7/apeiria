"""Own local embedding admission, worker lifetime and bounded calculation."""

import asyncio
import hashlib
import importlib.metadata
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from apeiria.db import DatabaseError
from apeiria.models.config import ModelSettings
from apeiria.models.embedding.catalog import available_models
from apeiria.models.generation.identity import embedding_space
from apeiria.models.generation.settlement import settle_calculation
from apeiria.models.ledger.records import Records
from apeiria.models.types import (
    EmbeddingModelOption,
    EmbeddingPreparation,
    EmbeddingRequest,
    EmbeddingResult,
    ModelCancelled,
    ModelError,
    ModelRef,
    RecordError,
    Usage,
)

if TYPE_CHECKING:
    from apeiria.models.embedding.worker import LocalEmbeddingWorker

CallScope = Callable[..., AbstractAsyncContextManager[None]]


class EmbeddingService:
    """Bind the local model worker to the process's shared call admission."""

    def __init__(
        self,
        records: Records,
        call_scope: CallScope,
        enabled: Callable[[], bool],
        embedding_dir: Path | None,
        active: Callable[[], bool],
    ) -> None:
        """Capture admission, ledger, local model path and activity predicate."""
        self._records = records
        self._call_scope = call_scope
        self._enabled = enabled
        self._embedding_dir = embedding_dir
        self._worker: LocalEmbeddingWorker | None = None
        self._active = active
        self._retired = False

    @staticmethod
    def models() -> tuple[EmbeddingModelOption, ...]:
        """List the local retrieval models supported by the pinned FastEmbed API."""
        return available_models()

    def selected(self, settings: ModelSettings) -> str | None:
        """Return the currently enabled local embedding selection, if any."""
        if (
            not self._enabled()
            or not settings.embedding.enabled
            or settings.embedding.model is None
        ):
            return None
        if settings.embedding.model not in {option.model for option in self.models()}:
            return None
        return settings.embedding.model

    async def retire_worker(self) -> None:
        """Mark the current worker obsolete after an embedding settings change."""
        self._retired = True

    async def release_if_retired(self) -> None:
        """Close an obsolete worker only after all captured operations finish."""
        if not self._retired or self._active():
            return
        worker = self._worker
        self._worker = None
        self._retired = False
        if worker is not None:
            await worker.close()

    async def close_worker(self) -> None:
        """Close the worker during process shutdown."""
        worker = self._worker
        self._worker = None
        if worker is not None:
            await worker.close()

    async def prepare_embedding(self, settings: ModelSettings) -> EmbeddingPreparation:
        """Explicitly download and probe the selected local model in its worker."""
        model = self._selected(settings)
        async with self._call_scope(
            model,
            embedding=True,
            active_error="同一任务必须先结束当前模型调用，再开始 Embedding",
        ):
            worker = self._get_worker()
            async with asyncio.timeout(3600):
                dimensions, version = await worker.prepare(model)
            return EmbeddingPreparation(
                model=model, dimensions=dimensions, engine_version=version
            )

    async def embed(
        self, settings: ModelSettings, request: EmbeddingRequest
    ) -> EmbeddingResult:
        """Encode one bounded batch and return only after Call and Attempt settle."""
        model = self._selected(settings)
        if request.model != ModelRef(supplier="fastembed", model=model):
            message = "Embedding 请求必须选择当前已启用的本地模型"
            raise ModelError("unavailable", message)
        try:
            version = importlib.metadata.version("fastembed")
        except importlib.metadata.PackageNotFoundError:
            message = "本地 Embedding 依赖未安装，请安装 local-embedding 可选依赖"
            raise ModelError("dependency_missing", message) from None
        fingerprint = hashlib.sha256(
            f"fastembed:{version}:{model}".encode()
        ).hexdigest()
        async with self._call_scope(
            fingerprint,
            embedding=True,
            active_error="同一任务必须先结束当前模型调用，再开始 Embedding",
        ):
            return await self._run_embedding(request, model, version, fingerprint)

    async def _run_embedding(
        self, request: EmbeddingRequest, model: str, version: str, fingerprint: str
    ) -> EmbeddingResult:
        """Persist a logical call and its one local inference attempt."""
        usage = Usage(
            input_items=len(request.inputs),
            input_characters=sum(len(item) for item in request.inputs),
        )
        try:
            call_id = await self._records.begin(request, model, fingerprint)
        except SQLAlchemyError, DatabaseError:
            message = "Embedding 调用意图无法保存，未启动本地计算"
            raise ModelError("record_unavailable", message) from None
        attempt = None
        try:
            attempt = await self._records.attempt(call_id, 1)
            result = await self._calculate_embedding(
                request, model, version, call_id, usage
            )
            await self._records.settle(
                attempt.id, "complete", attempt=True, usage=usage
            )
            await self._records.settle(call_id, "complete", usage=usage)
        except RecordError:
            raise
        except asyncio.CancelledError:
            await settle_calculation(
                self._records,
                call_id,
                attempt,
                "cancelled",
                usage,
                error_code="cancelled",
            )
            raise ModelCancelled(call_id) from None
        except TimeoutError:
            await settle_calculation(
                self._records,
                call_id,
                attempt,
                "failed",
                usage,
                error_code="deadline",
            )
            message = "本地 Embedding 计算达到整次期限"
            raise ModelError("deadline", message, call_id=call_id) from None
        except ModelError as exc:
            await settle_calculation(
                self._records,
                call_id,
                attempt,
                "failed",
                usage,
                error_code=exc.code,
            )
            exc.call_id = call_id
            raise
        except SQLAlchemyError, DatabaseError:
            raise RecordError(call_id) from None
        except Exception:
            await settle_calculation(
                self._records,
                call_id,
                attempt,
                "failed",
                usage,
                error_code="internal",
            )
            raise
        return result

    async def _calculate_embedding(
        self,
        request: EmbeddingRequest,
        model: str,
        version: str,
        call_id: str,
        usage: Usage,
    ) -> EmbeddingResult:
        """Run offline inference and validate the complete batch before settlement."""
        worker = self._get_worker()
        data, worker_version = await worker.embed(
            model, request.inputs, request.task, request.timeout
        )
        if worker_version != version:
            message = "本地 Embedding 运行时版本与调用快照不匹配"
            raise ModelError("runtime_mismatch", message)
        if len(data.vectors) != len(request.inputs):
            message = "本地 Embedding 返回的向量数量与输入不一致"
            raise ModelError("invalid_response", message)
        if request.dimensions is not None and data.dimensions != request.dimensions:
            message = "本地 Embedding 返回维数与请求不一致"
            raise ModelError("invalid_response", message)
        return EmbeddingResult(
            vectors=data.vectors,
            dimensions=data.dimensions,
            usage=usage,
            call_id=call_id,
            space_id=embedding_space(model, version, data.dimensions),
        )

    def _selected(self, settings: ModelSettings) -> str:
        """Require an explicitly enabled local model and an instance data path."""
        if not self._enabled():
            message = "模型服务未启用或正在关闭"
            raise ModelError("disabled", message)
        if not settings.embedding.enabled or settings.embedding.model is None:
            message = "本地 Embedding 未启用或尚未选择模型"
            raise ModelError("disabled", message)
        if settings.embedding.model not in {option.model for option in self.models()}:
            message = "当前本地 Embedding 模型不在支持目录中"
            raise ModelError("unsupported_model", message)
        if self._embedding_dir is None:
            message = "当前应用未配置本地 Embedding 数据目录"
            raise ModelError("unavailable", message)
        return settings.embedding.model

    def _get_worker(self) -> LocalEmbeddingWorker:
        """Construct the optional worker lazily after local-model admission."""
        if self._worker is None:
            if self._embedding_dir is None:
                message = "当前应用未配置本地 Embedding 数据目录"
                raise ModelError("unavailable", message)
            from apeiria.models.embedding.worker import LocalEmbeddingWorker

            self._worker = LocalEmbeddingWorker(self._embedding_dir)
        return self._worker
