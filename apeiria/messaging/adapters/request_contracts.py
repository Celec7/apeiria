"""Define native request values shared by platform adapters and the plugin."""

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

type Kind = Literal["friend", "group_add", "group_invite", "group_invited_join"]


class RequestError(ValueError):
    """Refuse an unavailable, ambiguous or inconsistent request operation."""


class RefusedError(RequestError):
    """Describe an effect known not to have succeeded."""


class ExpiredError(RefusedError):
    """Report authoritative evidence that this request is no longer actionable."""


class ResolvedError(RequestError):
    """Report an authoritative existing platform result without another decision."""

    def __init__(self, state: Literal["approved", "rejected"]) -> None:
        """Keep an existing native outcome separate from an API refusal."""
        super().__init__(state)
        self.state = state


class Incoming(BaseModel):
    """Separate stable native identity from display metadata and API credentials."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    platform: str = Field(min_length=1, max_length=128)
    bot: str = Field(min_length=1, max_length=256)
    kind: Kind
    key: tuple[str, ...] = Field(min_length=1)
    credential: dict[str, str | int | bool] = Field(repr=False)
    user: str | None = None
    group: str | None = None
    invited: str | None = None
    comment: str = Field(default="", max_length=65536)
    occurred_at_ms: int = Field(ge=0)
    user_name: str | None = None
    group_name: str | None = None

    @property
    def identity(self) -> str:
        """Hash versioned canonical native identity without mutable display fields."""
        content = json.dumps(
            ["apeiria.request.v1", self.platform, self.bot, self.kind, self.key],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        return hashlib.sha1(content, usedforsecurity=False).hexdigest()


class Decision(BaseModel):
    """Bind a native operator message to one explicit decision or reconciliation."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    actor: str = Field(min_length=1, max_length=256)
    source: str = Field(min_length=1, max_length=1024)
    action: Literal["approve", "reject", "pending", "approved", "rejected", "expired"]
    note: str = Field(default="", max_length=4096)


__all__ = [
    "Decision",
    "ExpiredError",
    "Incoming",
    "Kind",
    "RefusedError",
    "RequestError",
    "ResolvedError",
]
