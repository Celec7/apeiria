"""Platform-specific native actions."""

# ruff: noqa: TID252

from __future__ import annotations

from apeiria.messaging.adapters.base import BasePlatform
from apeiria.platforms.values import (
    PlatformKey,
)

from .. import spec_for
from ..action_support import (
    MarkdownDelta,
)


def build(key: PlatformKey) -> BasePlatform:
    """Build the Markdown action overlay."""
    return MarkdownDelta(spec_for(key), key.family)
