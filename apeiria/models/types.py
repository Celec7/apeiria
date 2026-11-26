"""Define vendor-independent generation inputs, content and settled results."""

import asyncio
import json
import math
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

_CONTINUATION_SIZE_LIMIT = 1_000_000
_CONTINUATION_SIZE_ERROR = "continuation state exceeds 1 MB"
_JSON_SCHEMA_SIZE_LIMIT = 16_384
_MAX_EMBEDDING_INPUTS = 128
_MAX_EMBEDDING_TEXT_CHARS = 8192
_MAX_EMBEDDING_INPUT_BYTES = 256 * 1024
_MAX_EMBEDDING_DIMENSIONS = 65_536
_MAX_RERANK_CANDIDATES = 128
_MAX_RERANK_TEXT_CHARS = 8192
_MAX_RERANK_INPUT_BYTES = 256 * 1024


def _validate_structured_output(
    json_output: bool,  # noqa: FBT001 - one validated field pair.
    json_schema: dict[str, JsonValue] | None,
) -> None:
    """Bound structured output declarations before provider translation."""
    if json_schema is None:
        return
    if json_output:
        reason = "json_output 与 json_schema 不能同时指定"
        raise ValueError(reason)
    if json_schema.get("type") != "object":
        reason = "json_schema 根节点必须是 object"
        raise ValueError(reason)
    try:
        encoded = json.dumps(
            json_schema,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        reason = "json_schema 必须是有效 JSON"
        raise ValueError(reason) from exc
    if len(encoded.encode("utf-8")) > _JSON_SCHEMA_SIZE_LIMIT:
        reason = "json_schema 超过 16 KiB"
        raise ValueError(reason)


class Value(BaseModel):
    """Validate independent immutable values at model service boundaries."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class ModelRef(Value):
    """Select an explicitly configured model within one supplier instance."""

    supplier: str = Field(min_length=1, max_length=128)
    model: str = Field(min_length=1, max_length=256)


class ModelCapabilities(Value):
    """Expose configured or precisely matched metadata without activating a client."""

    input_modalities: tuple[str, ...] | None = None
    context_window: int | None = Field(default=None, gt=0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    catalog_stale: bool | None = None


class Text(Value):
    """Retain an ordinary text block without interpreting it as an instruction."""

    type: Literal["text"] = "text"
    text: str
    phase: Literal["commentary", "final_answer"] | None = None


class Image(Value):
    """Carry an authorized image URL or data URL supplied by the consumer."""

    type: Literal["image"] = "image"
    url: str = Field(min_length=1)


class ToolCall(Value):
    """Preserve a complete tool call and its actual JSON argument text."""

    type: Literal["tool_call"] = "tool_call"
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: str


class Continuation(Value):
    """Carry versioned opaque protocol state with its compatible model binding."""

    protocol: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)
    binding: str = Field(pattern=r"^[0-9a-f]{64}$")
    state: dict[str, JsonValue] = Field(min_length=1, max_length=32)

    @field_validator("state")
    @classmethod
    def limit_state_size(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Bound serialized provider state before it enters a durable message."""
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > _CONTINUATION_SIZE_LIMIT:
            raise ValueError(_CONTINUATION_SIZE_ERROR)
        return value


class Thinking(Value):
    """Retain provider-visible reasoning with opaque replay state."""

    type: Literal["thinking"] = "thinking"
    text: str
    signature: str | None = Field(default=None, max_length=_CONTINUATION_SIZE_LIMIT)
    redacted: bool = False

    @model_validator(mode="after")
    def redacted_is_private(self) -> Thinking:
        """Keep redacted thinking opaque instead of presenting invented text."""
        if self.redacted and self.text:
            message = "redacted thinking 不能包含可读正文"
            raise ValueError(message)
        return self


class SystemMessage(Value):
    """Describe model rules or runtime context at one transcript position."""

    role: Literal["system"] = "system"
    content: str | tuple[Text, ...]
    sections: dict[str, str | None] | None = None
    tools_added: tuple[Tool, ...] | None = None
    tools_removed: tuple[str, ...] | None = None
    created_at_ms: int = Field(default=0, ge=0)


class UserMessage(Value):
    """Carry authorized user text and images as one logical turn."""

    role: Literal["user"] = "user"
    content: tuple[Text | Image, ...] = Field(min_length=1)


class AssistantMessage(Value):
    """Keep one provider output with the identity that produced it."""

    role: Literal["assistant"] = "assistant"
    content: tuple[Text | Thinking | ToolCall, ...] = ()
    provider: str = Field(default="", max_length=128)
    api: str = Field(default="", max_length=64)
    model: str = Field(default="", max_length=512)
    thinking_level: str | None = Field(default=None, max_length=64)
    provider_thinking_level: str | None = Field(default=None, max_length=64)
    response_id: str | None = Field(default=None, max_length=256)


class ToolResultMessage(Value):
    """Return one tool invocation's observed output as a distinct turn."""

    role: Literal["tool"] = "tool"
    tool_call_id: str = Field(min_length=1)
    tool_name: str = Field(default="", max_length=128)
    content: tuple[Text | Image, ...] = Field(min_length=1)
    is_error: bool = False


TranscriptMessage = Annotated[
    SystemMessage | UserMessage | AssistantMessage | ToolResultMessage,
    Field(discriminator="role"),
]


class Tool(Value):
    """Capture one step's schema without exposing a callable or plugin object."""

    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
    description: str
    parameters: dict[str, JsonValue]


ReasoningLevel = Literal["minimal", "low", "medium", "high", "xhigh", "max"]
CacheRetention = Literal["none", "short", "long"]
WireProtocol = Literal["chat_completions", "responses", "anthropic_messages"]


class WireCompat(Value):
    """Declare provider quirks explicitly instead of guessing from model names."""

    supports_mid_convo_system: bool = False
    supports_developer_role: bool = False
    reasoning_format: Literal["none", "reasoning_content"] = "none"
    requires_reasoning_content_on_assistant_messages: bool = False
    requires_assistant_after_tool_result: bool = False
    requires_non_null_assistant_content: bool = False
    requires_tool_result_name: bool = False
    cache_control_format: Literal["none", "anthropic"] = "none"
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = (
        "max_completion_tokens"
    )
    prompt_cache_key_mode: Literal[
        "none", "prompt_cache_key", "prompt_cache_options"
    ] = "none"
    supports_prompt_cache_retention: bool = False
    supports_reasoning_effort: bool = False


class GenerationRequest(Value):
    """Bind one provider-neutral transcript and its generation options."""

    model: ModelRef
    messages: tuple[TranscriptMessage, ...] = Field(min_length=1)
    caller: str = Field(min_length=1, max_length=128, pattern=r"^[\w.:-]+$")
    purpose: str = Field(min_length=1, max_length=64, pattern=r"^[\w.:-]+$")
    tools: tuple[Tool, ...] = ()
    max_output_tokens: int | None = Field(default=None, gt=0)
    temperature: float | None = Field(default=None, ge=0, le=2, allow_inf_nan=False)
    timeout: float = Field(default=120, gt=0, le=3600, allow_inf_nan=False)
    json_output: bool = False
    json_schema: dict[str, JsonValue] | None = None
    reasoning_level: ReasoningLevel | None = None
    cache_retention: CacheRetention = "none"
    session_id: str | None = Field(default=None, min_length=1, max_length=256)
    compat: WireCompat = Field(default_factory=WireCompat)
    provider_options: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def structured_output(self) -> GenerationRequest:
        """Bound structured output declarations before provider translation."""
        _validate_structured_output(self.json_output, self.json_schema)
        return self


class GenerationConfig(Value):
    """Describe one configured model's protocol and default generation identity."""

    protocol: WireProtocol
    model_id: str = Field(min_length=1, max_length=512)
    reasoning_level: ReasoningLevel | None = None
    cache_retention: CacheRetention = "none"
    identity: str = Field(pattern=r"^[0-9a-f]{64}$")


class EmbeddingRequest(Value):
    """Bind a bounded text batch to an explicitly selected embedding model."""

    model: ModelRef
    inputs: tuple[str, ...] = Field(min_length=1, max_length=_MAX_EMBEDDING_INPUTS)
    task: Literal["query", "document"]
    caller: str = Field(min_length=1, max_length=128, pattern=r"^[\w.:-]+$")
    purpose: str = Field(min_length=1, max_length=64, pattern=r"^[\w.:-]+$")
    dimensions: int | None = Field(default=None, ge=1, le=_MAX_EMBEDDING_DIMENSIONS)
    timeout: float = Field(default=120, gt=0, le=3600, allow_inf_nan=False)

    @model_validator(mode="after")
    def input_is_bounded(self) -> EmbeddingRequest:
        """Bound both individual and aggregate text before provider admission."""
        total = 0
        for text in self.inputs:
            if not text.strip():
                message = "embedding inputs must not be blank"
                raise ValueError(message)
            if len(text) > _MAX_EMBEDDING_TEXT_CHARS:
                message = "embedding input exceeds the text limit"
                raise ValueError(message)
            total += len(text.encode("utf-8"))
            if total > _MAX_EMBEDDING_INPUT_BYTES:
                message = "embedding batch exceeds the byte limit"
                raise ValueError(message)
        return self


class RerankRequest(Value):
    """Bind bounded candidate texts to an explicitly selected reranker."""

    model: ModelRef
    query: str = Field(min_length=1, max_length=_MAX_RERANK_TEXT_CHARS)
    candidates: tuple[str, ...] = Field(min_length=1, max_length=_MAX_RERANK_CANDIDATES)
    top_n: int = Field(ge=1, le=_MAX_RERANK_CANDIDATES)
    caller: str = Field(min_length=1, max_length=128, pattern=r"^[\w.:-]+$")
    purpose: str = Field(min_length=1, max_length=64, pattern=r"^[\w.:-]+$")
    timeout: float = Field(default=30, gt=0, le=3600, allow_inf_nan=False)

    @model_validator(mode="after")
    def inputs_are_bounded(self) -> RerankRequest:
        """Reject empty, overlong or oversized candidate batches before admission."""
        if self.top_n > len(self.candidates):
            message = "rerank top_n exceeds the candidate count"
            raise ValueError(message)
        if not self.query.strip():
            message = "rerank query must not be blank"
            raise ValueError(message)
        texts = (self.query, *self.candidates)
        if any(not text.strip() for text in texts):
            message = "rerank inputs must not be blank"
            raise ValueError(message)
        if any(len(text) > _MAX_RERANK_TEXT_CHARS for text in texts):
            message = "rerank input exceeds the text limit"
            raise ValueError(message)
        if sum(len(text.encode("utf-8")) for text in texts) > _MAX_RERANK_INPUT_BYTES:
            message = "rerank batch exceeds the byte limit"
            raise ValueError(message)
        return self


class Usage(Value):
    """Report known token counts without fabricating missing usage as zero."""

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cached_input_tokens: int | None = Field(default=None, ge=0)
    cache_creation_input_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    input_items: int | None = Field(default=None, ge=0)
    input_characters: int | None = Field(default=None, ge=0)
    candidates: int | None = Field(default=None, ge=0)
    rerank_units: int | None = Field(default=None, ge=0)


class EmbeddingData(Value):
    """Return one complete provider batch without exposing SDK values."""

    vectors: tuple[tuple[float, ...], ...] = Field(
        min_length=1, max_length=_MAX_EMBEDDING_INPUTS
    )
    dimensions: int = Field(ge=1, le=_MAX_EMBEDDING_DIMENSIONS)
    usage: Usage = Usage()
    request_id: str | None = None

    @model_validator(mode="after")
    def vectors_are_complete(self) -> EmbeddingData:
        """Reject mismatched dimensions and non-finite coordinates as a whole."""
        if any(len(vector) != self.dimensions for vector in self.vectors):
            message = "embedding vectors have inconsistent dimensions"
            raise ValueError(message)
        if any(not math.isfinite(value) for vector in self.vectors for value in vector):
            message = "embedding vectors must contain finite values"
            raise ValueError(message)
        return self


class EmbeddingResult(EmbeddingData):
    """Return validated vectors with their accounting and encoding-space identity."""

    call_id: str = Field(min_length=1)
    space_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class EmbeddingPreparation(Value):
    """Describe a model artifact that loaded and passed a local probe."""

    model: str = Field(min_length=1, max_length=256)
    dimensions: int = Field(ge=1, le=_MAX_EMBEDDING_DIMENSIONS)
    engine: Literal["fastembed"] = "fastembed"
    engine_version: str = Field(min_length=1, max_length=64)


class EmbeddingModelOption(Value):
    """Describe an explicitly downloadable local model from the pinned runtime."""

    model: str = Field(min_length=1, max_length=256)
    dimensions: int = Field(ge=1, le=_MAX_EMBEDDING_DIMENSIONS)
    file_size_gb: float = Field(gt=0, le=100, allow_inf_nan=False)
    quantized: bool = False


class RerankItem(Value):
    """Identify one candidate by its original position and provider score."""

    index: int = Field(ge=0, le=_MAX_RERANK_CANDIDATES - 1)
    score: float = Field(allow_inf_nan=False)


class RerankData(Value):
    """Return validated candidate positions in descending relevance order."""

    items: tuple[RerankItem, ...] = Field(
        min_length=1, max_length=_MAX_RERANK_CANDIDATES
    )
    candidate_count: int = Field(ge=1, le=_MAX_RERANK_CANDIDATES)
    usage: Usage = Usage()
    request_id: str | None = None

    @model_validator(mode="after")
    def results_are_valid(self) -> RerankData:
        """Reject out-of-range, duplicate or incorrectly ordered result indices."""
        indices = tuple(item.index for item in self.items)
        if any(index >= self.candidate_count for index in indices):
            message = "rerank result index is outside the candidate batch"
            raise ValueError(message)
        if len(indices) != len(set(indices)):
            message = "rerank result indices must be unique"
            raise ValueError(message)
        if any(
            left.score < right.score
            for left, right in zip(self.items, self.items[1:], strict=False)
        ):
            message = "rerank results must be ordered by descending score"
            raise ValueError(message)
        return self


class RerankResult(RerankData):
    """Return a fully settled reranking result with its ledger call reference."""

    call_id: str = Field(min_length=1)


class GenerationDelta(Value):
    """Expose text, thinking or tool fragments without executing partial calls."""

    kind: Literal["text", "reasoning", "tool_arguments"]
    text: str
    index: int = 0
    call_id: str | None = None
    name: str | None = None


class GenerationResult(Value):
    """Return assembled output only after its call ledger is reliably settled."""

    call_id: str
    message: AssistantMessage
    finish: Literal["complete", "truncated", "filtered"]
    usage: Usage
    request_id: str | None = None


class ModelError(ValueError):
    """Expose a stable safe failure category and optional logical call identity."""

    def __init__(self, code: str, message: str, *, call_id: str | None = None) -> None:
        """Retain diagnostics without raw supplier bodies, URLs or credentials."""
        super().__init__(message)
        self.code = code
        self.call_id = call_id


class ModelCancelled(asyncio.CancelledError):
    """Preserve a known logical call identity after cancellation settlement."""

    def __init__(self, call_id: str) -> None:
        """Keep native cancellation semantics while exposing the settled call ID."""
        super().__init__()
        self.call_id = call_id


class RecordError(ModelError):
    """Distinguish failed accounting from the actual generation outcome."""

    def __init__(self, call_id: str, result: GenerationResult | None = None) -> None:
        """Preserve available output while forbidding automatic request replay."""
        super().__init__(
            "record_unsettled",
            "模型调用记录未可靠结算；请核对记录，不要因此重新发送请求",
            call_id=call_id,
        )
        self.result = result
