"""Validate independent Harness admission and finite execution resources."""

from typing import Literal

from pydantic import Field, model_validator

from apeiria.models import ModelRef

from .attention import AttentionPolicy
from .base import Value


class Settings(Value):
    """Keep the IM agent disabled until an explicit model binding is available."""

    enabled: bool = False
    context_mode: Literal["session", "heuristic"] = "session"
    model: ModelRef | None = None
    allow_mention_all: bool = False
    review_model: ModelRef | None = None
    judgment_enabled: bool = True
    judgment_model: ModelRef | None = None
    watchdog_model: ModelRef | None = None
    watchdog_interval_steps: int = Field(default=4, ge=2, le=24)
    attention: AttentionPolicy = Field(default_factory=AttentionPolicy)
    debounce_seconds: float = Field(default=2, ge=0, le=60, allow_inf_nan=False)
    max_wait_seconds: float = Field(default=6, ge=0, le=120, allow_inf_nan=False)
    timeout: float = Field(default=300, gt=0, le=3600, allow_inf_nan=False)
    max_steps: int = Field(default=24, ge=1, le=256)
    heuristic_target_budget: int | None = Field(default=None, ge=2048, le=200_000)
    heuristic_memory_enabled: bool = False
    shutdown_timeout: float = Field(default=30, gt=0, le=300, allow_inf_nan=False)

    @model_validator(mode="after")
    def binding(self) -> Settings:
        """Reject an enabled agent without choosing or enabling a model implicitly."""
        if self.max_wait_seconds < self.debounce_seconds:
            raise ValueError("最大收集等待必须不短于安静间隔")
        if self.enabled and self.model is None:
            reason = "启用 Harness 前需要显式选择正式模型"
            raise ValueError(reason)
        return self
