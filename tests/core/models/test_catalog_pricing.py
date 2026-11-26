"""Verify model catalog, protocols, retry, ledger and settings."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from apeiria.models import (
    EmbeddingData,
    EmbeddingRequest,
    ModelRef,
    Usage,
)
from apeiria.models.catalog.service import ModelCatalog
from apeiria.models.pricing.book import PriceBook, estimate_cost
from apeiria.models.types import RerankData, RerankItem, RerankRequest
from tests.support.models import endpoint as endpoint


def test_catalog_is_available_offline(tmp_path) -> None:
    """Expose bundled suppliers and models without creating a cache."""
    catalog = ModelCatalog(tmp_path)
    page = catalog.search(supplier_id="deepseek", limit=5)
    presets = catalog.presets(query="deepseek")
    status = catalog.status()
    assert page.total > 0
    assert all("deepseek" in item.supplier_id.lower() for item in page.items)
    assert presets
    assert status.cached_at is None
    assert status.model_count > 0
    assert not (tmp_path / "data/models/catalog-cache.json").exists()


def test_embedding_and_rerank_bounds() -> None:
    """Reject invalid vectors and ambiguous ranking results at the API edge."""
    reference = ModelRef(supplier="local", model="selected")
    EmbeddingRequest(
        model=reference,
        inputs=("one", "two"),
        task="query",
        caller="test.plugin",
        purpose="search",
    )
    with pytest.raises(ValidationError):
        EmbeddingData(vectors=((1.0,),), dimensions=2)
    with pytest.raises(ValidationError):
        EmbeddingData(vectors=((float("nan"),),), dimensions=1)
    RerankRequest(
        model=reference,
        query="query",
        candidates=("a", "b"),
        top_n=2,
        caller="test.plugin",
        purpose="search",
    )
    with pytest.raises(ValidationError):
        RerankData(
            items=(RerankItem(index=0, score=0.1), RerankItem(index=1, score=0.9)),
            candidate_count=2,
        )


def test_pricing_uses_declared_rates_and_reports_partial_usage() -> None:
    """Keep exact decimal costs and expose missing token categories."""
    book = PriceBook(
        source="models.dev",
        source_version="f" * 64,
        currency="USD",
        pricing={
            "text": {
                "input": {
                    "price": 0.25,
                    "cache": {"read": 0.1, "write": 0.5},
                },
                "output": {"price": 1},
            }
        },
    )
    value = estimate_cost(
        book,
        Usage(
            input_tokens=10,
            cached_input_tokens=4,
            cache_creation_input_tokens=2,
            output_tokens=3,
        ),
        at=datetime(2026, 10, 30, tzinfo=UTC),
    )
    assert value.status == "complete"
    assert value.amount == "0.0000054"
    assert value.currency == "USD"
    partial = estimate_cost(
        PriceBook(
            source="models.dev",
            source_version="f" * 64,
            currency="USD",
            pricing={"text": {"input": {"price": 0.25}, "output": {"price": 1}}},
        ),
        Usage(input_tokens=10),
        at=datetime(2026, 10, 30, tzinfo=UTC),
    )
    assert partial.status == "partial"
    assert partial.amount == "0.0000025"
    assert "usage_incomplete" in partial.reasons
