"""Serialize model settings publication and resource handover."""

import asyncio
from collections.abc import Awaitable, Callable

from apeiria.models.config import ModelSettings
from apeiria.models.embedding.service import EmbeddingService
from apeiria.models.generation.identity import supplier_hash
from apeiria.models.runtime.collaborators import CallAdmission, ClientRegistry
from apeiria.models.types import ModelError


class SettingsSwitcher:
    """Publish validated settings before releasing retired resources."""

    def __init__(
        self,
        clients: ClientRegistry,
        embedding: EmbeddingService,
        admission: CallAdmission,
        current: Callable[[], ModelSettings],
        publish: Callable[[ModelSettings], None],
        enabled: Callable[[], bool],
        closing: Callable[[], bool],
        start: Callable[[], Awaitable[None]],
    ) -> None:
        """Bind clients, embedding worker, admission and model state callbacks."""
        self._clients = clients
        self._embedding = embedding
        self._admission = admission
        self._current = current
        self._publish = publish
        self._enabled = enabled
        self._closing = closing
        self._start = start
        self._lock = asyncio.Lock()
        self._switches: set[asyncio.Task[None]] = set()

    async def apply(self, settings: ModelSettings) -> None:
        """Apply validated configuration without cancelling an in-flight switch."""
        task = asyncio.create_task(self._apply(settings))
        self._switches.add(task)
        task.add_done_callback(self._finished)
        await asyncio.shield(task)

    async def drain(self) -> None:
        """Wait for admitted switches without abandoning them on close cancellation."""
        cancelled = False
        while True:
            tasks = tuple(
                task for task in self._switches if task is not asyncio.current_task()
            )
            if not tasks:
                break
            try:
                await asyncio.shield(asyncio.gather(*tasks, return_exceptions=True))
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError

    async def _apply(self, settings: ModelSettings) -> None:
        """Serialize one settings switch and its resource handover."""
        candidate = settings.model_copy(deep=True, update={"enabled": self._enabled()})
        async with self._lock:
            if self._closing():
                message = "模型服务正在关闭，不能应用新配置"
                raise ModelError("disabled", message)
            if self._current().embedding != candidate.embedding:
                await self._embedding.retire_worker()
            current = (
                {supplier_hash(supplier) for supplier in candidate.suppliers.values()}
                if self._enabled()
                else set()
            )
            await self._clients.retire(current)
            self._publish(candidate)
            await self._clients.release_retired(self._admission.active_configs)
            await self._embedding.release_if_retired()
            if self._enabled():
                await self._start()

    def _finished(self, task: asyncio.Task[None]) -> None:
        """Release switch ownership and report an unexpected detached failure."""
        self._switches.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None and not isinstance(error, ModelError):
            from nonebot.log import logger

            logger.error(
                "Model settings switch failed after its waiter left ({})",
                type(error).__name__,
            )
