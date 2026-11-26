"""Describe plugin-owned request state and notice records."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from apeiria.messaging.adapters.request_contracts import Incoming

type State = Literal[
    "pending", "processing", "approved", "rejected", "failed", "unknown", "expired"
]


class Request(Incoming):
    """Retain one request's current outcome independently of notice delivery."""

    id: str = Field(pattern=r"^[0-9a-f]{40}$")
    state: State = "pending"
    actor: str | None = None
    error: str | None = None
    created_at_ms: int
    completed_at_ms: int | None = None
    automatic: bool = False
    targets: tuple[str, ...] = ()
    revision: int = 0


class Notice(BaseModel):
    """Track each initial or result notice without treating intent as delivery."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    request: str
    target: str
    stage: str
    state: Literal["waiting", "sending", "sent", "failed", "unknown"] = "waiting"
    revision: int = 0
    outcome: State | None = None
    actor: str | None = None
    detail: str | None = None
    messages: tuple[str, ...] = ()
    error: str | None = None
