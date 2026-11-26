"""Expose normalized, provider-independent web results and failures."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class Value(BaseModel):
    """Keep provider-independent results immutable at this capability boundary."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class WebError(ValueError):
    """Report a stable web operation failure without upstream response content."""

    def __init__(self, code: str) -> None:
        """Retain only a safe category suitable for user-facing tool output."""
        self.code = code
        super().__init__(code)


class SearchHit(Value):
    """Describe one normalized search result with its original query rank."""

    query: str
    rank: int
    title: str = ""
    url: str
    excerpt: str = ""
    published_at: str | None = None


class QueryResult(Value):
    """Retain the independent outcome of one requested search query."""

    query: str
    status: Literal["success", "failed"]
    error: str | None = None
    results: tuple[SearchHit, ...] = ()


class SearchResult(Value):
    """Return ordered, de-duplicated hits and all per-query outcomes."""

    queries: tuple[QueryResult, ...]
    results: tuple[SearchHit, ...]
    missing_queries: tuple[str, ...] = ()


class Page(Value):
    """Describe fetched page content and metadata known to the provider."""

    url: str
    final_url: str | None = None
    title: str = ""
    content: str
    locally_truncated: bool = False
