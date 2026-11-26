"""Estimate effective model context use before Harness generation calls."""

import json
import math

from pydantic import Field

from apeiria.harness.types import ExecutionError, Value
from apeiria.models import GenerationRequest, Image, ModelCapabilities, SystemMessage

DEFAULT_OUTPUT_RESERVE = 4096
MIN_OUTPUT_RESERVE = 256
MAX_IMAGE_ESTIMATE = 1024
PROTOCOL_OVERHEAD = 32


class InputBudget(Value):
    """Report a conservative request estimate against known model capacity."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=1)
    capacity: int = Field(gt=0)

    @property
    def total_tokens(self) -> int:
        """Return estimated input plus the output capacity reserved for the call."""
        return self.input_tokens + self.output_tokens

    @property
    def fits(self) -> bool:
        """Whether the estimate and output reserve fit the declared context window."""
        return self.total_tokens <= self.capacity

    @property
    def should_compact(self) -> bool:
        """Whether estimated request use reaches the default three-quarter trigger."""
        return self.total_tokens * 4 >= self.capacity * 3


def for_request(
    request: GenerationRequest, capabilities: ModelCapabilities
) -> InputBudget | None:
    """Estimate a request only when the selected model has a known context window."""
    capacity = capabilities.context_window
    if capacity is None:
        return None
    output = capabilities.max_output_tokens or DEFAULT_OUTPUT_RESERVE
    output = min(output, max(MIN_OUTPUT_RESERVE, capacity // 8))
    return InputBudget(
        input_tokens=estimate_input(request), output_tokens=output, capacity=capacity
    )


def estimate_input(request: GenerationRequest) -> int:
    """Conservatively count text, declarations, image placeholders and protocol cost."""
    text_bytes = 0
    image_estimate = 0
    for message in request.messages:
        text_bytes += 12
        if isinstance(message, SystemMessage):
            if isinstance(message.content, str):
                text_bytes += len(message.content.encode("utf-8"))
            else:
                text_bytes += _blocks_bytes(message.content)
            continue
        for item in message.content:
            if isinstance(item, Image):
                encoded = item.url.encode("utf-8")
                image_estimate += max(
                    MAX_IMAGE_ESTIMATE,
                    math.ceil(len(encoded) / 3) if item.url.startswith("data:") else 0,
                )
            else:
                text_bytes += len(
                    json.dumps(
                        item.model_dump(mode="json"),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode("utf-8")
                )
    schema_bytes = sum(
        len(
            json.dumps(
                item.model_dump(mode="json"),
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        for item in request.tools
    )
    variable = math.ceil(text_bytes / 3) + math.ceil(schema_bytes / 3)
    return PROTOCOL_OVERHEAD + variable + image_estimate


def _blocks_bytes(blocks: tuple) -> int:
    """Count serialized non-image blocks without interpreting their content."""
    return sum(
        len(
            json.dumps(
                block.model_dump(mode="json"),
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        for block in blocks
    )


def bound_request(
    request: GenerationRequest, capabilities: ModelCapabilities
) -> tuple[GenerationRequest, InputBudget | None]:
    """Apply the output reserve and reject known hard context overflows."""
    budget = for_request(request, capabilities)
    if budget is None:
        return request, None
    request = request.model_copy(update={"max_output_tokens": budget.output_tokens})
    if not budget.fits:
        raise ExecutionError(
            "context_limit", "当前模型输入超过已知上下文容量，未发送请求"
        )
    return request, budget
