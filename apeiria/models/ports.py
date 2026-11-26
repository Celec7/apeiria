"""Define the consumer-facing model capability contracts."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING, Protocol

from apeiria.models.types import (
    EmbeddingPreparation,
    EmbeddingRequest,
    EmbeddingResult,
    GenerationConfig,
    GenerationDelta,
    GenerationRequest,
    GenerationResult,
    ModelCapabilities,
    ModelRef,
    RerankRequest,
    RerankResult,
    WireCompat,
)

if TYPE_CHECKING:
    from apeiria.models.config import ModelSettings
    from apeiria.models.ledger import (
        CallDetail,
        CallFilters,
        CallPage,
        DailyFilters,
        DailyPage,
    )

__all__ = [
    "ModelAdministration",
    "ModelEmbedder",
    "ModelGenerator",
    "ModelLedgerReader",
    "ModelReranker",
    "ModelRetrieval",
    "ModelService",
]


class ModelGenerator(Protocol):
    """Describe the generation capabilities consumed by application modules."""

    def capabilities(self, reference: ModelRef) -> ModelCapabilities:
        """Return configured or catalog metadata without activating a client."""
        ...

    def compat(self, reference: ModelRef) -> WireCompat:
        """Resolve wire compatibility without creating a provider client."""
        ...

    def generation_config(self, reference: ModelRef) -> GenerationConfig:
        """Return protocol, defaults and identity for one configured model."""
        ...

    def stream(
        self, request: GenerationRequest
    ) -> AbstractAsyncContextManager[AsyncIterator[GenerationDelta | GenerationResult]]:
        """Admit one call and expose provisional fragments followed by one result."""
        ...

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        """Collect the settled result without exposing provisional fragments."""
        ...


class ModelEmbedder(Protocol):
    """Describe the optional local embedding call capability."""

    @property
    def embedding_model(self) -> str | None:
        """Return the enabled local embedding selection, if any."""
        ...

    async def prepare_embedding(self) -> EmbeddingPreparation:
        """Download and probe the selected local embedding model."""
        ...

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        """Encode one bounded input batch and settle its accounting."""
        ...


class ModelReranker(Protocol):
    """Describe the optional remote rerank capability."""

    @property
    def rerank_model(self) -> ModelRef | None:
        """Return the enabled rerank selection, if any."""
        ...

    async def rerank(self, request: RerankRequest) -> RerankResult:
        """Rank one bounded candidate batch through the selected provider."""
        ...


class ModelRetrieval(ModelEmbedder, ModelReranker, Protocol):
    """Expose optional retrieval capabilities without generation or ledger."""


class ModelLedgerReader(Protocol):
    """Expose retained model call and daily aggregate reads."""

    async def calls(self, filters: CallFilters) -> CallPage:
        """Read bounded call summaries."""
        ...

    async def call(self, identity: str) -> CallDetail | None:
        """Read one call and its ordered attempts."""
        ...

    async def daily(self, filters: DailyFilters) -> DailyPage:
        """Read retained daily aggregates."""
        ...


class ModelService(
    ModelGenerator,
    ModelEmbedder,
    ModelReranker,
    ModelLedgerReader,
    Protocol,
):
    """Expose every model capability available to plugins and extensions."""


class ModelAdministration(ModelService, Protocol):
    """Expose model calls, ledger reads and settings administration."""

    async def apply_settings(self, settings: ModelSettings) -> None:
        """Apply one validated settings value to future calls."""
        ...

    def settings_snapshot(self) -> ModelSettings:
        """Return the settings currently published to new calls."""
        ...
