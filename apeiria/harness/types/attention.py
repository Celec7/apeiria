"""Bound attention policy, overrides and pacing without executing anything."""

from pydantic import Field

from .base import Value


class AttentionPolicy(Value):
    """Bound ordinary attention independently from model judgment and expression."""

    proactive: bool = True
    talkativeness: float = Field(default=0.5, ge=0, le=1, allow_inf_nan=False)
    capacity: int = Field(default=1, ge=1, le=10)
    refill_seconds: float = Field(default=60, gt=0, le=3600, allow_inf_nan=False)
    minimum_interval_seconds: float = Field(
        default=15, ge=0, le=3600, allow_inf_nan=False
    )
    reply_cooldown_seconds: float = Field(
        default=60, ge=0, le=3600, allow_inf_nan=False
    )


class AttentionOverride(Value):
    """Override only the per-channel participation controls that may vary locally."""

    proactive: bool | None = None
    talkativeness: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)

    def apply(self, defaults: AttentionPolicy) -> AttentionPolicy:
        """Resolve null as following the supplied process-wide defaults."""
        return defaults.model_copy(update=self.model_dump(exclude_none=True))


class AttentionConfiguration(Value):
    """Expose one channel's durable override revision independently from defaults."""

    channel_id: int = Field(ge=1)
    revision: int = Field(default=0, ge=0)
    overrides: AttentionOverride = Field(default_factory=AttentionOverride)


class AttentionPacing(Value):
    """Retain only the scalar state needed to validate the next attention charge."""

    balance: float = Field(ge=0, le=10, allow_inf_nan=False)
    capacity: int = Field(ge=1, le=10)
    refilled_at_ms: int = Field(ge=0)
    refill_interval_ms: int = Field(ge=1)
