"""Serialize extension mutations and reject overlapping writers."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from apeiria.extensions.types import ExtensionError

__all__ = ["MutationBusyError", "Mutations"]


class MutationBusyError(ExtensionError):
    """Reject a second extension mutation while one owns the environment."""


class Mutations:
    """Admit one extension mutation at a time within this process."""

    def __init__(self) -> None:
        """Create an idle gate without touching the environment."""
        self._active = False
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def enter(self) -> AsyncGenerator[None]:
        """Own the single mutation slot for the duration of the context."""
        if self._active:
            message = "扩展操作正在执行，请等待当前操作结束"
            raise MutationBusyError(message)
        self._active = True
        try:
            async with self._lock:
                yield
        finally:
            self._active = False
