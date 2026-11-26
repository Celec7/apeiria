"""Define native plugin configuration and validate its policy."""

from pydantic import BaseModel, Field


class Options(BaseModel):
    """Configure group selection and the repeating policy."""

    priority: int = 9
    """NoneBot matcher priority; lower values run earlier after restart."""

    probability: float = Field(default=0.25, ge=0, le=1)
    """Chance to repeat each eligible message after the threshold is reached."""
    threshold: int = Field(default=3, ge=2)
    """Consecutive matching messages from alternating senders needed to qualify."""
    cooldown: float = Field(default=60, ge=0, allow_inf_nan=False)
    """Minimum seconds between send attempts in one group, across content changes."""
    allowlist: set[str] = Field(default_factory=set)
    """Allowed shared scene names; empty allows every supported non-private scene."""
    blocklist: set[str] = Field(default_factory=set)
    """Excluded shared scene names; exclusion takes precedence."""


class Config(BaseModel):
    """Expose the repeater through native plugin configuration."""

    repeater: Options = Field(default_factory=Options)
    """Group repeating policy; changes take effect after the application restarts."""
