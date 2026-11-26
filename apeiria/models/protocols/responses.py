"""Translate OpenAI Responses input and events to the neutral model contract."""

import hashlib
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, Literal, cast

from openai import APIError, AsyncOpenAI
from openai.types.responses import ResponseInputItemParam, ToolParam

from apeiria.models.generation.transcript import (
    decode_signature,
    encode_signature,
    tool_result_text,
    transform,
)
from apeiria.models.protocols.errors import model_error
from apeiria.models.types import (
    AssistantMessage,
    Continuation,
    GenerationDelta,
    GenerationRequest,
    GenerationResult,
    Image,
    ModelError,
    SystemMessage,
    Text,
    Thinking,
    ToolCall,
    ToolResultMessage,
    Usage,
    UserMessage,
)


def _input(request: GenerationRequest, binding: str) -> list[ResponseInputItemParam]:
    """Translate ordered transcript turns without private SDK state."""
    result: list[dict[str, Any]] = []
    for message in request.messages:
        if isinstance(message, SystemMessage):
            result.append(_system_input(message, request))
        elif isinstance(message, UserMessage):
            result.append(_message_input(message))
        elif isinstance(message, AssistantMessage):
            result.extend(_assistant_input(message, binding))
        elif isinstance(message, ToolResultMessage):
            result.extend(_tool_input(message))
        else:
            raise ModelError("unsupported_content", "Responses 历史内容无法表示")
    return cast("list[ResponseInputItemParam]", result)


def _system_input(message: SystemMessage, request: GenerationRequest) -> dict[str, Any]:
    """Render one system turn in the selected Responses role."""
    content = (
        message.content
        if isinstance(message.content, str)
        else "".join(block.text for block in message.content)
    )
    return {
        "role": "developer" if request.compat.supports_developer_role else "system",
        "content": [{"type": "input_text", "text": content}],
    }


def _tool_input(message: ToolResultMessage) -> list[dict[str, Any]]:
    """Translate one tool result into a Responses function output item."""
    return [
        {
            "type": "function_call_output",
            "call_id": message.tool_call_id,
            "output": tool_result_text(message),
        }
    ]


def _assistant_input(message: AssistantMessage, binding: str) -> list[dict[str, Any]]:
    """Preserve assistant text, reasoning and function calls in logical order."""
    result: list[dict[str, Any]] = []
    pending: list[Text] = []
    for block in message.content:
        if isinstance(block, Text):
            if pending and pending[-1].phase != block.phase:
                _flush_assistant_text(pending, result)
            pending.append(block)
        elif isinstance(block, ToolCall):
            _flush_assistant_text(pending, result)
            result.append(
                {
                    "type": "function_call",
                    "call_id": block.id,
                    "name": block.name,
                    "arguments": block.arguments,
                }
            )
        elif isinstance(block, Thinking):
            _flush_assistant_text(pending, result)
            state = decode_signature(block.signature)
            if (
                state is None
                or state.protocol != "openai.responses"
                or state.version != 1
                or state.binding != binding
            ):
                continue
            item_id = state.state.get("item_id")
            summary = state.state.get("summary")
            encrypted_content = state.state.get("encrypted_content")
            if (
                not isinstance(item_id, str)
                or not isinstance(summary, list)
                or not all(isinstance(text, str) for text in summary)
                or (
                    encrypted_content is not None
                    and not isinstance(encrypted_content, str)
                )
            ):
                continue
            result.append(
                {
                    "type": "reasoning",
                    "id": item_id,
                    "summary": [
                        {"type": "summary_text", "text": text} for text in summary
                    ],
                    "encrypted_content": encrypted_content,
                }
            )
    _flush_assistant_text(pending, result)
    return result


def _flush_assistant_text(pending: list[Text], result: list[dict[str, Any]]) -> None:
    """Append pending text as an assistant message before a following item."""
    while pending:
        phase = pending[0].phase
        text: list[str] = []
        while pending and pending[0].phase == phase:
            text.append(pending.pop(0).text)
        message: dict[str, Any] = {"role": "assistant", "content": "".join(text)}
        if phase is not None:
            message["phase"] = phase
        result.append(message)


def _message_input(message: UserMessage) -> dict[str, Any]:
    """Translate user text or image blocks to Responses content."""
    content: list[dict[str, Any]] = []
    for block in message.content:
        if isinstance(block, Text):
            if block.phase is not None:
                raise ModelError("unsupported_content", "仅 assistant 文本可带 phase")
            content.append({"type": "input_text", "text": block.text})
        elif isinstance(block, Image):
            content.append(
                {"type": "input_image", "image_url": block.url, "detail": "auto"}
            )
        else:
            raise ModelError("unsupported_content", "Responses 不支持此消息内容")
    return {"role": "user", "content": content}


def _options(request: GenerationRequest) -> dict[str, Any]:
    """Encode only explicit generation options and this request's tool snapshot."""
    options: dict[str, Any] = {"store": False}
    options["include"] = ["reasoning.encrypted_content"]
    if request.max_output_tokens is not None:
        options["max_output_tokens"] = request.max_output_tokens
    if request.temperature is not None:
        options["temperature"] = request.temperature
    if request.json_schema is not None:
        options["text"] = {
            "format": {
                "type": "json_schema",
                "name": "structured_output",
                "strict": True,
                "schema": request.json_schema,
            }
        }
    elif request.json_output:
        options["text"] = {"format": {"type": "json_object"}}
    if request.tools:
        options["tools"] = cast(
            "list[ToolParam]",
            [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                    "strict": False,
                }
                for tool in request.tools
            ],
        )
    reasoning = _reasoning_options(request)
    if reasoning is not None:
        options["reasoning"] = reasoning
    _cache_options(request, options)
    return options


def _cache_options(request: GenerationRequest, options: dict[str, Any]) -> None:
    """Apply Responses cache routing under the configured compatibility flags."""
    mode = request.compat.prompt_cache_key_mode
    if request.session_id is not None and mode in {
        "prompt_cache_key",
        "prompt_cache_options",
    }:
        options["prompt_cache_key"] = request.session_id
    if request.session_id is not None and mode == "prompt_cache_options":
        options["prompt_cache_options"] = {"ttl": request.cache_retention}
    if (
        request.compat.supports_prompt_cache_retention
        and request.cache_retention != "none"
    ):
        options["prompt_cache_retention"] = (
            "24h" if request.cache_retention == "long" else "in_memory"
        )


def _reasoning_options(request: GenerationRequest) -> dict[str, Any] | None:
    """Resolve neutral reasoning and Responses-private context/summary options."""
    value = request.provider_options.get("reasoning", request.reasoning_level)
    result: dict[str, Any] = {}
    if isinstance(value, str):
        result["effort"] = value
    elif isinstance(value, dict):
        result.update(value)
    summary = request.provider_options.get("reasoning_summary")
    if isinstance(summary, str):
        result["summary"] = summary
    context = request.provider_options.get("reasoning_context")
    if isinstance(context, str):
        result["context"] = context
    return result or None


class Responses:
    """Own one lazy-created asynchronous Responses API client."""

    def __init__(self, base_url: str, key: str, binding: str) -> None:
        """Create an SDK client with retries disabled for Models ownership."""
        self._client = AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0)
        self._binding_seed = binding

    async def close(self) -> None:
        """Release the asynchronous connection pool before the event loop exits."""
        await self._client.close()

    async def stream(
        self, request: GenerationRequest, model: str, call_id: str
    ) -> AsyncGenerator[GenerationDelta | GenerationResult]:
        """Yield normalized deltas and one result from the terminal response event."""
        binding = hashlib.sha256(f"{self._binding_seed}\0{model}".encode()).hexdigest()
        transformed = transform(request, "responses", model)
        try:
            async with await self._client.responses.create(
                model=model,
                input=_input(transformed, binding),
                stream=True,
                timeout=min(request.timeout, 60),
                **_options(transformed),
            ) as response:
                async for event in self._consume(
                    response,
                    call_id,
                    binding,
                    provider=request.model.supplier,
                    model=model,
                ):
                    yield event
        except APIError as exc:
            raise model_error(exc, call_id) from None

    @staticmethod
    async def _consume(
        response: Any,
        call_id: str,
        binding: str,
        *,
        provider: str,
        model: str,
    ) -> AsyncIterator[GenerationDelta | GenerationResult]:
        """Translate semantic events while requiring a successful terminal event."""
        request_id = response.response.headers.get("x-request-id")
        terminal = False
        calls: dict[int, tuple[str | None, str | None]] = {}
        async for event in response:
            if terminal:
                raise ModelError(
                    "invalid_stream", "模型在终态后继续返回内容", call_id=call_id
                )
            kind = event.type
            if (
                kind == "response.output_item.added"
                and event.item.type == "function_call"
            ):
                calls[event.output_index] = (event.item.call_id, event.item.name)
            elif kind in {"response.completed", "response.incomplete"}:
                terminal = True
                is_incomplete = kind == "response.incomplete"
                result = _result(
                    event.response,
                    call_id,
                    request_id,
                    binding=binding,
                    incomplete=is_incomplete,
                    provider=provider,
                    model=model,
                )
                yield result
            elif kind in {"response.failed", "error"}:
                raise ModelError(
                    "supplier_error", "模型服务未能完成请求", call_id=call_id
                )
            else:
                delta = _delta(event, calls)
                if delta is not None:
                    yield delta

        if not terminal:
            raise ModelError(
                "incomplete_stream", "模型流未包含有效终态", call_id=call_id
            )


def _delta(
    event: Any, calls: dict[int, tuple[str | None, str | None]]
) -> GenerationDelta | None:
    """Translate one visible Responses delta and remember streamed call identity."""
    kind = event.type
    if kind in {"response.output_text.delta", "response.refusal.delta"}:
        return (
            GenerationDelta(kind="text", index=event.output_index, text=event.delta)
            if event.delta
            else None
        )
    if kind == "response.reasoning_summary_text.delta":
        return (
            GenerationDelta(
                kind="reasoning", index=event.output_index, text=event.delta
            )
            if event.delta
            else None
        )
    if kind == "response.function_call_arguments.delta":
        call_id_value, name = calls.get(event.output_index, (None, None))
        return GenerationDelta(
            kind="tool_arguments",
            index=event.output_index,
            call_id=call_id_value,
            name=name,
            text=event.delta,
        )
    return None


def _result(
    response: Any,
    call_id: str,
    request_id: str | None,
    *,
    binding: str,
    incomplete: bool = False,
    provider: str,
    model: str,
) -> GenerationResult:
    """Build a neutral result from the SDK's authoritative terminal response."""
    if response.status not in {"completed", "incomplete"}:
        raise ModelError("invalid_stream", "模型流返回了无效终态", call_id=call_id)
    complete = not incomplete and response.status == "completed"
    blocks: list[Text | Thinking | ToolCall] = []
    for item in response.output:
        item_blocks, item_complete = _output_item(item, call_id, binding)
        blocks.extend(item_blocks)
        complete = complete and item_complete

    if not complete:
        blocks = [
            block.model_copy(update={"signature": None})
            if isinstance(block, Thinking)
            else block
            for block in blocks
            if not isinstance(block, ToolCall)
        ]
    details = response.incomplete_details
    finish = (
        "complete"
        if complete
        else "filtered"
        if details and details.reason == "content_filter"
        else "truncated"
    )
    usage = response.usage
    input_details = usage.input_tokens_details if usage else None
    output_details = usage.output_tokens_details if usage else None
    return GenerationResult(
        call_id=call_id,
        message=AssistantMessage(
            content=tuple(blocks),
            provider=provider,
            api="responses",
            model=model,
            response_id=request_id,
        ),
        finish=finish,
        usage=Usage(
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            cached_input_tokens=input_details.cached_tokens if input_details else None,
            cache_creation_input_tokens=(
                getattr(input_details, "cache_write_tokens", None)
                if input_details
                else None
            ),
            reasoning_tokens=output_details.reasoning_tokens
            if output_details
            else None,
        ),
        request_id=request_id,
    )


def _output_item(
    item: Any, call_id: str, binding: str
) -> tuple[list[Text | Thinking | ToolCall], bool]:
    """Map one terminal output item and report whether it is fully usable."""
    if item.type == "message":
        blocks: list[Text | Thinking | ToolCall] = [
            _output_part(part, call_id, item.phase) for part in item.content
        ]
        return blocks, item.status == "completed"
    if item.type == "function_call":
        if item.status not in {None, "completed"}:
            return [], False
        tool = ToolCall(id=item.call_id, name=item.name, arguments=item.arguments)
        return [tool], True
    if item.type == "reasoning":
        summary = tuple(part.text for part in item.summary)
        complete = item.status in {None, "completed"}
        state = (
            Continuation(
                protocol="openai.responses",
                version=1,
                binding=binding,
                state={
                    "item_id": item.id,
                    "summary": list(summary),
                    "encrypted_content": item.encrypted_content,
                },
            )
            if complete
            else None
        )
        return [
            Thinking(
                text="".join(summary),
                signature=encode_signature(state) if state is not None else None,
            )
        ], complete
    raise ModelError(
        "unsupported_content", "Responses 返回了未声明的输出类型", call_id=call_id
    )


def _output_part(
    part: Any, call_id: str, phase: Literal["commentary", "final_answer"] | None
) -> Text:
    """Map readable text and refusal content without exposing SDK objects."""
    if part.type == "output_text":
        if part.annotations:
            raise ModelError(
                "unsupported_content",
                "Responses 输出含有未映射的引用标注",
                call_id=call_id,
            )
        return Text(text=part.text, phase=phase)
    if part.type == "refusal":
        return Text(text=part.refusal, phase=phase)
    raise ModelError(
        "unsupported_content", "Responses 返回了无法表示的内容", call_id=call_id
    )
