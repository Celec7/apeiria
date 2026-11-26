"""Define native plugin configuration and validate its policy."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Options(BaseModel):
    """Configure callers, trigger cleanup and optional native reaction feedback."""

    priority: int = 8
    """NoneBot matcher priority; lower values run earlier after restart."""

    model_config = ConfigDict(extra="forbid")
    permission: Literal["all", "admin"] = "all"
    """Allow any caller or native superusers and proven platform administrators."""
    remove_trigger: bool = False
    """Also delete the caller's trigger message after target deletion succeeds."""
    feedback: Literal["silent", "reaction"] = "reaction"
    """Stay silent or attempt platform reactions; unsupported APIs only log."""


class Config(BaseModel):
    """Expose revoke policy through native plugin configuration."""

    revoke: Options = Field(default_factory=Options)
    """Referenced bot-message deletion; policy edits require application restart."""
