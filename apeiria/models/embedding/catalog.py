"""Define stable task prefixes for the explicitly supported local encoders."""

from typing import Literal

from apeiria.models.types import EmbeddingModelOption

Task = Literal["query", "document"]
_QWEN_QUERY_PREFIX = (
    "Instruct: Given the query, retrieve relevant messages from the conversation.\n"
    "Query:"
)


def available_models() -> tuple[EmbeddingModelOption, ...]:
    """List the local retrieval models supported by the pinned FastEmbed API."""
    return (
        EmbeddingModelOption(
            model="Qwen/Qwen3-Embedding-0.6B-Q",
            dimensions=1024,
            file_size_gb=1.12,
            quantized=True,
        ),
        EmbeddingModelOption(
            model="Qwen/Qwen3-Embedding-0.6B",
            dimensions=1024,
            file_size_gb=2.38,
        ),
        EmbeddingModelOption(
            model="intfloat/multilingual-e5-large",
            dimensions=1024,
            file_size_gb=2.24,
        ),
    )


def embedding_prefixes(model: str) -> tuple[str, str]:
    """Return the fixed query and document prefixes for one supported model."""
    if model.startswith("Qwen/Qwen3-Embedding-0.6B"):
        return _QWEN_QUERY_PREFIX, ""
    if model == "intfloat/multilingual-e5-large":
        return "query: ", "passage: "
    return "", ""


def format_embedding_inputs(model: str, inputs: list[str], task: Task) -> list[str]:
    """Apply the same immutable query/document mapping used by encoding identity."""
    query_prefix, document_prefix = embedding_prefixes(model)
    prefix = query_prefix if task == "query" else document_prefix
    return [f"{prefix}{text}" for text in inputs]
