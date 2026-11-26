"""Define the small durable state used by the Git-only update engine."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from apeiria.updates.types import Bundle, CandidateInputs, Preview

Channel = Literal["stable", "dev"]
Phase = Literal[
    "prepared", "applying", "verifying", "committed", "rolled_back", "failed"
]
FrontendKind = Literal["release", "build"]


class UpdateRecord(BaseModel):
    """Retain one update attempt without the retired operation state machine."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    channel: Channel
    target_ref: str = Field(min_length=1, max_length=1024)
    preview: Preview
    candidate: CandidateInputs | None = None
    frontend_kind: FrontendKind
    frontend: Bundle | None = None
    frontend_dist: Path | None = None
    database_backup: Path | None = None
    previous_dist: Path | None = None
    phase: Phase = "prepared"
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    token_expires_at: float
    error: str | None = None
    created_at: float
    updated_at: float

    @property
    def base_commit(self) -> str:
        """Return the exact checkout that this attempt started from."""
        return self.preview.source.head

    @property
    def target_commit(self) -> str:
        """Return the exact commit that this attempt would install."""
        return self.preview.target.id
