"""Describe public memory tool arguments and result values."""

from typing import Literal

from pydantic import Field

from apeiria.harness.types import Value
from apeiria.memory import (
    MemoryAttribution,
    MemoryAudience,
    MemoryIntent,
    MemorySubjectKind,
)
from apeiria.messaging import MessageRef


class SearchMemory(Value):
    """Select one bounded memory search with explicit history toggles."""

    query: str = Field(min_length=1, max_length=2048)
    include_historical: bool = False
    include_archived: bool = False
    limit: int = Field(default=10, ge=1, le=20)


class ReadMemory(Value):
    """Select one stable memory identity for a visibility-checked read."""

    identity: str = Field(pattern=r"^[0-9a-f]{32}$")


class WriteMemory(Value):
    """Describe one model proposal without writing storage columns directly."""

    intent: MemoryIntent
    target_memory_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    subject: MemorySubjectKind = "person"
    attribution: MemoryAttribution = "direct"
    assertion: str = Field(default="", max_length=4000)
    audience: MemoryAudience | None = None
    evidence: tuple[MessageRef, ...] = Field(default=(), max_length=8)
    valid_until_ms: int | None = Field(default=None, ge=0)


class EraseMemory(Value):
    """Request one authorized erasure of a previously cited memory identity."""

    identity: str = Field(pattern=r"^[0-9a-f]{32}$")
    reason: Literal["user_request"] = "user_request"
