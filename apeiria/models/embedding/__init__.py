"""Expose model embedding metadata and input formatting."""

from apeiria.models.embedding.catalog import (
    available_models,
    embedding_prefixes,
    format_embedding_inputs,
)

__all__ = ["available_models", "embedding_prefixes", "format_embedding_inputs"]
