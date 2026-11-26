"""Compute model identities and request limits without owning clients."""

import hashlib
import json
from typing import TYPE_CHECKING

from apeiria.models.config import ModelConfig, SupplierConfig
from apeiria.models.embedding.catalog import embedding_prefixes
from apeiria.models.pricing.book import PriceBook
from apeiria.models.types import GenerationRequest

if TYPE_CHECKING:
    from apeiria.models.catalog.service import ModelCatalog


def supplier_hash(supplier: SupplierConfig) -> str:
    """Identify generation connection settings without consumer-only capabilities."""
    configured = supplier.model_dump(
        exclude={
            "rerank_endpoint": True,
            "compat": True,
            "models": {
                "__all__": {
                    "input_modalities",
                    "compat",
                    "thinking_level_map",
                    "provider_options",
                    "reasoning_level",
                    "cache_retention",
                }
            },
        }
    )
    encoded = json.dumps(configured, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def embedding_space(model: str, version: str, dimensions: int) -> str:
    """Identify a compatible local encoding space without including credentials."""
    query_prefix, document_prefix = embedding_prefixes(model)
    value = json.dumps(
        {
            "engine": "fastembed",
            "engine_version": version,
            "model": model,
            "dimensions": dimensions,
            "query_prefix": query_prefix,
            "document_prefix": document_prefix,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def with_model_output_limit(
    request: GenerationRequest, configured_output_limit: int | None
) -> GenerationRequest:
    """Apply an explicit model cap only when the request omitted one."""
    if request.max_output_tokens is None and configured_output_limit is not None:
        return request.model_copy(update={"max_output_tokens": configured_output_limit})
    return request


def price_book(
    request: GenerationRequest,
    supplier: SupplierConfig,
    model: ModelConfig,
    catalog: ModelCatalog | None,
) -> PriceBook | None:
    """Resolve explicit custom rates before an exact catalog endpoint match."""
    if model.pricing is not None:
        encoded = json.dumps(
            model.pricing,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        return PriceBook(
            source="custom",
            source_version=hashlib.sha256(encoded).hexdigest(),
            currency=model.pricing_currency,
            pricing=model.pricing,
        )
    if catalog is None:
        return None
    return catalog.price_book(
        request.model.supplier,
        model.id,
        supplier.protocol,
        supplier.base_url,
    )
