"""Validate explicitly selected supplier instances without activating clients."""

from typing import Annotated, Literal

from pydantic import Field, JsonValue, field_validator, model_validator

from apeiria.models.types import (
    CacheRetention,
    ModelRef,
    ReasoningLevel,
    Value,
    WireCompat,
)


class ModelConfig(Value):
    """Keep an upstream identity and caller-selected capability or output limits."""

    id: str = Field(min_length=1, max_length=512)
    enabled: bool = True
    input_modalities: (
        tuple[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_+./-]{0,63}$")], ...] | None
    ) = Field(default=None, min_length=1, max_length=32)
    context_window: int | None = Field(default=None, gt=0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    pricing: dict[str, JsonValue] | None = None
    pricing_currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    compat: WireCompat | None = None
    thinking_level_map: dict[str, JsonValue] | None = None
    provider_options: dict[str, JsonValue] | None = None
    reasoning_level: ReasoningLevel | None = None
    cache_retention: CacheRetention = "none"


class SupplierConfig(Value):
    """Configure one endpoint, protocol and immutable credential reference."""

    name: str = Field(min_length=1, max_length=128)
    base_url: str
    protocol: Literal["chat_completions", "responses", "anthropic_messages"] = (
        "chat_completions"
    )
    credential: str | None = Field(default=None, min_length=1, max_length=128)
    rerank_endpoint: str | None = None
    enabled: bool = True
    compat: WireCompat | None = None
    models: dict[Annotated[str, Field(min_length=1, max_length=256)], ModelConfig] = (
        Field(default_factory=dict)
    )

    @field_validator("base_url")
    @classmethod
    def endpoint(cls, value: str) -> str:
        """Reject embedded credentials and ambiguous endpoint query parameters."""
        from urllib.parse import urlsplit

        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            message = "模型服务地址必须是无内嵌凭据、查询或片段的 HTTP(S) 地址"
            raise ValueError(message)
        return value.rstrip("/") + "/"

    @field_validator("rerank_endpoint")
    @classmethod
    def rerank_url(cls, value: str | None) -> str | None:
        """Validate an explicit Cohere v2-compatible rerank endpoint."""
        if value is None:
            return None
        from urllib.parse import urlsplit

        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            message = "Rerank 地址必须是无内嵌凭据、查询或片段的 HTTP(S) 地址"
            raise ValueError(message)
        return value


class EmbeddingSettings(Value):
    """Select an optional local embedding model without loading its runtime."""

    enabled: bool = False
    model: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def enabled_model_is_selected(self) -> EmbeddingSettings:
        """Require a concrete model selection before local calls can be admitted."""
        if self.enabled and self.model is None:
            message = "启用本地 Embedding 前必须选择模型"
            raise ValueError(message)
        return self


class RerankSettings(Value):
    """Select an optional remote reranker from an explicitly configured supplier."""

    enabled: bool = False
    model: ModelRef | None = None

    @model_validator(mode="after")
    def enabled_model_is_selected(self) -> RerankSettings:
        """Require an explicit model whenever remote reranking is enabled."""
        if self.enabled and self.model is None:
            message = "启用 Rerank 前必须选择模型"
            raise ValueError(message)
        return self


class ModelSettings(Value):
    """Control model admission, bounded retries and call-detail retention."""

    enabled: bool = False
    suppliers: dict[
        Annotated[str, Field(min_length=1, max_length=128)], SupplierConfig
    ] = Field(default_factory=dict)
    retries: int = Field(default=2, ge=0, le=5)
    retry_wait: float = Field(default=30, ge=0, le=300, allow_inf_nan=False)
    shutdown_timeout: float = Field(default=30, gt=0, le=300, allow_inf_nan=False)
    detail_retention_days: int = Field(default=90, ge=1, le=3650)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    rerank: RerankSettings = Field(default_factory=RerankSettings)
