"""Define the WebTools surface consumed by management routes."""

import asyncio
from typing import Protocol

from apeiria.webtools.config import Settings
from apeiria.webtools.types import Page, SearchResult

__all__ = ["WebToolsService"]


class WebToolsService(Protocol):
    """Expose provider-backed reads without client lifecycle control."""

    settings: Settings

    async def search(
        self,
        queries: tuple[str, ...],
        *,
        limit: int,
        deadline: float,
        cancelled: asyncio.Event,
    ) -> SearchResult:
        """Search validated unique queries."""
        ...

    async def read(
        self,
        url: str,
        *,
        deadline: float,
        cancelled: asyncio.Event,
    ) -> Page:
        """Read one public HTTP(S) URL."""
        ...
