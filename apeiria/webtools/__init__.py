"""Expose optional provider-backed web tools and their stable values."""

from apeiria.webtools.config import Settings
from apeiria.webtools.types import Page, SearchResult, WebError

__all__ = [
    "Page",
    "SearchResult",
    "Settings",
    "WebError",
]
