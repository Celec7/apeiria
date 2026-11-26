"""Translate Anthropic Messages requests and streams to the model contract."""

import base64
import hashlib
import json
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlsplit, urlunsplit

from anthropic import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AsyncAnthropic,
)

from apeiria.models.generation.transcript import (
    content_text,
    decode_signature,
    encode_signature,
    transform,
)
from apeiria.models.protocols.errors import status_error, stream_error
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

_SUPPORTED_STOPS = frozenset(
    {
        "end_turn",
        "tool_use",
        "stop_sequence",
        "pause_turn",
        "refusal",
        "max_tokens",
        "model_context_window_exceeded",
    }
)
_INCOMPLETE_STOPS = frozenset(
    {"max_tokens", "model_context_window_exceeded", "pause_turn"}
)
_IGNORED_EVENTS = frozenset(
    {
        "message_start",
        "message_delta",
        "content_block_stop",
        "ping",
        "text",
        "thinking",
        "input_json",
        "signature",
        "citation",
    }
)
_THINKING_BUDGETS = {
    "minimal": 1024,
    "low": 2048,
    "medium": 4096,
    "high": 8192,
    "xhigh": 16384,
    "max": 32768,
}


@dataclass(slots=True)
class _Prefix:
    """Track request settings and messages used to bind signed thinking blocks."""

    base: dict[str, Any]
    messages: list[dict[str, Any]]

    def binding(self, partial: list[dict[str, Any]]) -> str:
        """Hash the exact prompt prefix before one assistant content block."""
        messages = [*self.messages]
        if partial:
            messages.append({"role": "assistant", "content": partial})
        source = json.dumps(
            {"base": self.base, "messages": messages},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(source.encode()).hexdigest()


@dataclass(slots=True)
class _ResultContext:
    """Carry one stream's stable identifiers and provisional tool fragments."""

    call_id: str
    request_id: str | None
    prefix: _Prefix
    arguments: dict[int, str]
    provider: str
    model: str


class AnthropicMessages:
    """Own one lazy-created asynchronous Anthropic Messages client."""

    def __init__(self, base_url: str, key: str, binding: str) -> None:
        """Create a client with SDK retries disabled for Models ownership."""
        self._client = AsyncAnthropic(
            api_key=key,
            base_url=_messages_base_url(base_url),
            max_retries=0,
            timeout=60,
        )
        self._binding_seed = binding

    async def close(self) -> None:
        """Release the asynchronous connection pool before the event loop exits."""
        await self._client.close()

    async def stream(
        self, request: GenerationRequest, model: str, call_id: str
    ) -> AsyncGenerator[GenerationDelta | GenerationResult]:
        """Yield normalized events while requiring the SDK's final message event."""
        try:
            parameters, prefix = _prepare(request, model, self._binding_seed)
            async with self._client.messages.stream(**parameters) as response:
                assembly = _Assembly(
                    _ResultContext(
                        call_id,
                        response.request_id,
                        prefix,
                        {},
                        request.model.supplier,
                        model,
                    )
                )
                async for event in response:
                    for value in assembly.accept(event):
                        yield value
                if not assembly.terminal:
                    raise ModelError(
                        "incomplete_stream",
                        "模型流未包含有效终态",
                        call_id=call_id,
                    )
        except APITimeoutError:
            raise ModelError(
                "timeout", "模型请求超时，未自动重试", call_id=call_id
            ) from None
        except APIConnectionError:
            raise ModelError(
                "connection", "模型连接中断，未自动重试", call_id=call_id
            ) from None
        except APIStatusError as exc:
            raise status_error(
                exc.status_code,
                _error_type(exc.body),
                exc.response.headers,
                call_id,
            ) from None
        except APIError:
            raise stream_error(call_id) from None


def _error_type(body: Any) -> str | None:
    """Extract only Anthropic's stable error category from its private body."""
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    value = error.get("type")
    return value if isinstance(value, str) else None


def _messages_base_url(value: str) -> str:
    """Remove a trailing API version because the Anthropic SDK adds `/v1`."""
    parts = urlsplit(value)
    path = parts.path.rstrip("/")
    path = path.removesuffix("/v1")
    return urlunsplit((parts.scheme, parts.netloc, path + "/", "", ""))


class _Assembly:
    """Keep provider fragments provisional until a complete message stop."""

    def __init__(self, context: _ResultContext) -> None:
        """Capture the request data needed to assemble one terminal message."""
        self.context = context
        self.tools: dict[int, tuple[str, str]] = {}
        self.terminal = False

    def accept(self, event: Any) -> list[GenerationDelta | GenerationResult]:
        """Translate one SDK event without executing partial tool arguments."""
        if self.terminal:
            raise ModelError(
                "invalid_stream",
                "模型在终态后继续返回内容",
                call_id=self.context.call_id,
            )
        kind = event.type
        if kind == "content_block_start":
            self._start_block(event)
        elif kind == "content_block_delta":
            delta = self._delta(event)
            return [delta] if delta is not None else []
        elif kind == "message_stop":
            self.terminal = True
            return [_result(event.message, self.context)]
        elif kind == "error":
            raise ModelError(
                "supplier_error",
                "模型服务未能完成请求",
                call_id=self.context.call_id,
            )
        elif kind not in _IGNORED_EVENTS:
            raise ModelError(
                "unsupported_content",
                "Anthropic 返回了未声明的流事件",
                call_id=self.context.call_id,
            )
        return []

    def _start_block(self, event: Any) -> None:
        """Remember tool identity before any argument fragments arrive."""
        if event.content_block.type == "tool_use":
            self.tools[event.index] = (event.content_block.id, event.content_block.name)

    def _delta(self, event: Any) -> GenerationDelta | None:
        """Translate one supported content delta and retain tool JSON exactly."""
        delta = event.delta
        if delta.type == "text_delta":
            return GenerationDelta(kind="text", index=event.index, text=delta.text)
        if delta.type == "thinking_delta":
            return GenerationDelta(
                kind="reasoning", index=event.index, text=delta.thinking
            )
        if delta.type == "input_json_delta":
            call_id, name = self.tools.get(event.index, (None, None))
            if call_id is None or name is None:
                raise ModelError(
                    "invalid_stream",
                    "工具参数早于对应工具标识",
                    call_id=self.context.call_id,
                )
            self.context.arguments[event.index] = (
                self.context.arguments.get(event.index, "") + delta.partial_json
            )
            return GenerationDelta(
                kind="tool_arguments",
                index=event.index,
                call_id=call_id,
                name=name,
                text=delta.partial_json,
            )
        if delta.type not in {"signature_delta", "citations_delta"}:
            raise ModelError(
                "unsupported_content",
                "Anthropic 返回了未声明的增量内容",
                call_id=self.context.call_id,
            )
        return None


def _prepare(
    request: GenerationRequest, model: str, binding_seed: str
) -> tuple[dict[str, Any], _Prefix]:
    """Build Messages parameters and provider-bound reasoning prefix state."""
    _validate_request(request)
    transformed = transform(request, "anthropic_messages", model)
    leading_system, _ = _split_system(transformed)
    system = _system_blocks(leading_system)
    tools = [
        {
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.parameters,
        }
        for tool in request.tools
    ]
    thinking = _thinking_config(request)
    binding = hashlib.sha256(f"{binding_seed}\0{model}".encode()).hexdigest()
    base: dict[str, Any] = {
        "binding": binding,
        "model": model,
        "system": system,
        "tools": tools,
        "max_tokens": request.max_output_tokens,
        "thinking": thinking,
    }
    parameters: dict[str, Any] = {
        "model": model,
        "max_tokens": request.max_output_tokens,
    }
    if system:
        parameters["system"] = system
    if tools:
        parameters["tools"] = cast("list[Any]", tools)
    if request.json_schema is not None:
        parameters["output_config"] = {
            "format": {
                "type": "json_schema",
                "schema": request.json_schema,
            }
        }
    if thinking is not None:
        parameters["thinking"] = thinking

    prefix = _Prefix(base=base, messages=[])
    _messages(transformed, prefix)
    if not any(message["role"] == "user" for message in prefix.messages):
        raise ModelError("unsupported_content", "Anthropic Messages 需要用户消息")
    parameters["messages"] = cast("list[Any]", prefix.messages)
    _apply_cache_control(parameters, request)
    return parameters, prefix


def _validate_request(request: GenerationRequest) -> None:
    """Reject options that the shared call contract cannot represent safely."""
    if request.max_output_tokens is None:
        raise ModelError(
            "unsupported_option", "Anthropic Messages 请求需要 max_output_tokens"
        )
    if request.json_output:
        raise ModelError(
            "unsupported_option",
            "Anthropic Messages 不支持未约束的 JSON 输出模式",
        )
    if request.temperature is not None:
        raise ModelError("unsupported_option", "Anthropic Messages 已移除 temperature")


def _split_system(
    request: GenerationRequest,
) -> tuple[list[SystemMessage], list[Any]]:
    """Separate the stable leading system prefix from runtime system updates."""
    leading: list[SystemMessage] = []
    rest: list[Any] = []
    in_leading = True
    for message in request.messages:
        if in_leading and isinstance(message, SystemMessage):
            leading.append(message)
        else:
            in_leading = False
            if (
                isinstance(message, SystemMessage)
                and not request.compat.supports_mid_convo_system
            ):
                leading.append(message)
            else:
                rest.append(message)
    return leading, rest


def _system_blocks(messages: list[SystemMessage]) -> list[dict[str, Any]]:
    """Render leading system messages as ordered Anthropic text blocks."""
    result: list[dict[str, Any]] = []
    for message in messages:
        blocks = (
            (Text(text=message.content),)
            if isinstance(message.content, str)
            else message.content
        )
        for block in blocks:
            if not isinstance(block, Text):
                raise ModelError("unsupported_content", "Anthropic system 只支持文字")
            result.append({"type": "text", "text": block.text})
    return result


def _messages(request: GenerationRequest, prefix: _Prefix) -> list[dict[str, Any]]:
    """Encode conversational turns and apply per-block signature validation."""
    _leading, rest = _split_system(request)
    result = prefix.messages
    index = 0
    while index < len(rest):
        message = rest[index]
        if isinstance(message, SystemMessage):
            content = (
                message.content
                if isinstance(message.content, str)
                else "".join(block.text for block in message.content)
            )
            result.append({"role": "system", "content": content})
            index += 1
            continue
        if isinstance(message, UserMessage):
            result.append(_user_message(message))
            index += 1
            continue
        if isinstance(message, AssistantMessage):
            value = _assistant_message(message, prefix)
            if value is not None:
                result.append(value)
            index += 1
            continue
        if isinstance(message, ToolResultMessage):
            blocks: list[dict[str, Any]] = []
            while index < len(rest) and isinstance(rest[index], ToolResultMessage):
                current = rest[index]
                blocks.append(_tool_result(current))
                index += 1
            if index < len(rest) and isinstance(rest[index], UserMessage):
                blocks.extend(_user_blocks(rest[index]))
                index += 1
            result.append({"role": "user", "content": blocks})
            continue
        raise ModelError("unsupported_content", "Anthropic 历史内容无法表示")
    return result


def _user_message(message: UserMessage) -> dict[str, Any]:
    """Encode one user message while retaining text and supported image sources."""
    return {"role": "user", "content": _user_blocks(message)}


def _user_blocks(message: UserMessage) -> list[dict[str, Any]]:
    """Render user text and images without fetching remote content locally."""
    content: list[dict[str, Any]] = []
    for block in message.content:
        if isinstance(block, Text):
            content.append({"type": "text", "text": block.text})
        elif isinstance(block, Image):
            content.append({"type": "image", "source": _image_source(block.url)})
        else:
            raise ModelError("unsupported_content", "Anthropic 用户消息内容不受支持")
    return content


def _tool_result(message: ToolResultMessage) -> dict[str, Any]:
    """Encode one tool result as an immediate user turn block."""
    text = content_text(block for block in message.content if isinstance(block, Text))
    if any(isinstance(block, Image) for block in message.content):
        content: str | list[dict[str, Any]] = [
            {"type": "text", "text": text},
            *(
                {"type": "image", "source": _image_source(block.url)}
                for block in message.content
                if isinstance(block, Image)
            ),
        ]
    else:
        content = text
    result: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": message.tool_call_id,
        "content": content,
    }
    if message.is_error:
        result["is_error"] = True
    return result


def _assistant_message(
    message: AssistantMessage, prefix: _Prefix
) -> dict[str, Any] | None:
    """Replay only valid provider state and preserve ordered assistant blocks."""
    content: list[dict[str, Any]] = []
    has_tool_call = any(isinstance(block, ToolCall) for block in message.content)
    for block in message.content:
        value: dict[str, Any] | None
        if isinstance(block, Text):
            value = {"type": "text", "text": block.text}
        elif isinstance(block, ToolCall):
            value = _tool_call_input(block)
        elif isinstance(block, Thinking):
            value = _thinking_input(
                block,
                prefix,
                content,
                has_tool_call=has_tool_call,
            )
        else:
            raise ModelError("unsupported_content", "Anthropic assistant 内容不受支持")
        if value is not None:
            content.append(value)
    return {"role": "assistant", "content": content} if content else None


def _tool_call_input(block: ToolCall) -> dict[str, Any]:
    """Validate and translate one prior tool call into an Anthropic block."""
    try:
        arguments = json.loads(block.arguments)
    except json.JSONDecodeError:
        raise ModelError(
            "unsupported_content", "Anthropic 历史工具参数不是有效 JSON"
        ) from None
    if not isinstance(arguments, dict):
        raise ModelError("unsupported_content", "Anthropic 工具参数必须是 JSON 对象")
    return {
        "type": "tool_use",
        "id": block.id,
        "name": block.name,
        "input": arguments,
    }


def _thinking_input(
    block: Thinking,
    prefix: _Prefix,
    partial: list[dict[str, Any]],
    *,
    has_tool_call: bool,
) -> dict[str, Any] | None:
    """Verify a signed thinking block before replaying it into a later request."""
    state = decode_signature(block.signature)
    if (
        state is None
        or state.protocol != "anthropic.messages"
        or state.version != 1
        or state.binding != prefix.base["binding"]
    ):
        if has_tool_call:
            raise ModelError(
                "continuation_mismatch",
                "Anthropic 思考签名与当前工具请求前缀不匹配",
            )
        return None
    raw = state.state.get("block")
    prefix_hash = state.state.get("prefix")
    matches = prefix_hash == prefix.binding(partial)
    valid_block = _valid_reasoning_block(raw, block.text)
    if matches and valid_block:
        return cast("dict[str, Any]", raw)
    if has_tool_call:
        raise ModelError(
            "continuation_mismatch",
            "Anthropic 思考签名与当前工具请求前缀不匹配",
        )
    return None


def _valid_reasoning_block(value: Any, text: str) -> bool:
    """Check the only two private reasoning payloads that this protocol replays."""
    if not isinstance(value, dict):
        return False
    if value.get("type") == "thinking":
        return (
            value.get("thinking") == text
            and isinstance(value.get("signature"), str)
            and bool(value["signature"])
        )
    if value.get("type") == "redacted_thinking":
        return text == "" and isinstance(value.get("data"), str) and bool(value["data"])
    return False


def _image_source(value: str) -> dict[str, str]:
    """Translate a supported remote or base64 image without fetching it locally."""
    if value.startswith("data:"):
        header, separator, data = value.partition(",")
        media_type = header[5:].removesuffix(";base64")
        if (
            not separator
            or not header.endswith(";base64")
            or media_type not in {"image/jpeg", "image/png", "image/gif", "image/webp"}
        ):
            raise ModelError(
                "unsupported_content", "Anthropic 图片 data URL 格式不受支持"
            )
        try:
            base64.b64decode(data, validate=True)
        except ValueError:
            raise ModelError(
                "unsupported_content", "Anthropic 图片 data URL 无效"
            ) from None
        return {"type": "base64", "media_type": media_type, "data": data}
    parts = urlsplit(value)
    if parts.scheme == "https" and parts.hostname and not parts.username:
        return {"type": "url", "url": value}
    raise ModelError(
        "unsupported_content", "Anthropic 图片需要 HTTPS URL 或 base64 data URL"
    )


def _result(message: Any, context: _ResultContext) -> GenerationResult:
    """Assemble only a complete provider message and authoritative usage."""
    stop = message.stop_reason
    if stop not in _SUPPORTED_STOPS:
        raise ModelError(
            "invalid_stream",
            "Anthropic 流未包含有效结束原因",
            call_id=context.call_id,
        )
    complete = stop not in _INCOMPLETE_STOPS
    content = _output_blocks(message, context)
    _validate_tool_stop(stop, content, context.call_id)
    if not complete:
        content = _incomplete_blocks(content)
    return GenerationResult(
        call_id=context.call_id,
        message=AssistantMessage(
            content=tuple(content),
            provider=context.provider,
            api="anthropic_messages",
            model=context.model,
            response_id=context.request_id,
        ),
        finish=("filtered" if stop == "refusal" else "complete")
        if complete
        else "truncated",
        usage=_usage(message.usage),
        request_id=context.request_id,
    )


def _output_blocks(
    message: Any, context: _ResultContext
) -> list[Text | Thinking | ToolCall]:
    """Map final content while binding each signed block to its exact prefix."""
    content: list[Text | Thinking | ToolCall] = []
    partial: list[dict[str, Any]] = []
    for index, item in enumerate(message.content):
        raw = item.model_dump(mode="json", exclude_none=True)
        content.append(_output_block(item, raw, index, partial, context))
        partial.append(raw)
    return content


def _output_block(
    item: Any,
    raw: dict[str, Any],
    index: int,
    partial: list[dict[str, Any]],
    context: _ResultContext,
) -> Text | Thinking | ToolCall:
    """Translate one supported final block and reject lossy provider content."""
    if item.type == "text":
        return _output_text(item, context.call_id)
    if item.type == "thinking":
        return _output_thinking(item, raw, partial, context)
    if item.type == "redacted_thinking":
        return _output_redacted(raw, partial, context)
    if item.type == "tool_use":
        return _output_tool(item, index, context)
    raise ModelError(
        "unsupported_content",
        "Anthropic 返回了未映射的内容块",
        call_id=context.call_id,
    )


def _output_text(item: Any, call_id: str) -> Text:
    """Map text only when it carries no provider citation annotations."""
    if getattr(item, "citations", None):
        raise ModelError(
            "unsupported_content",
            "Anthropic 输出含有未映射的引用标注",
            call_id=call_id,
        )
    return Text(text=item.text)


def _output_thinking(
    item: Any,
    raw: dict[str, Any],
    partial: list[dict[str, Any]],
    context: _ResultContext,
) -> Thinking:
    """Retain visible thinking and its exact provider signature."""
    if not _valid_reasoning_block(raw, item.thinking):
        raise ModelError(
            "invalid_stream", "Anthropic 思考块缺少有效签名", call_id=context.call_id
        )
    return _thinking_result(item.thinking, raw, partial, context.prefix)


def _output_redacted(
    raw: dict[str, Any],
    partial: list[dict[str, Any]],
    context: _ResultContext,
) -> Thinking:
    """Retain opaque redacted thinking that must accompany a later tool result."""
    if not _valid_reasoning_block(raw, ""):
        raise ModelError(
            "invalid_stream", "Anthropic 加密思考块缺少数据", call_id=context.call_id
        )
    return _thinking_result("", raw, partial, context.prefix, redacted=True)


def _thinking_result(
    text: str,
    raw: dict[str, Any],
    partial: list[dict[str, Any]],
    prefix: _Prefix,
    *,
    redacted: bool = False,
) -> Thinking:
    """Attach versioned opaque state for one exact provider message prefix."""
    return Thinking(
        text=text,
        redacted=redacted,
        signature=encode_signature(
            Continuation(
                protocol="anthropic.messages",
                version=1,
                binding=prefix.base["binding"],
                state={"block": raw, "prefix": prefix.binding(partial)},
            )
        ),
    )


def _output_tool(item: Any, index: int, context: _ResultContext) -> ToolCall:
    """Validate raw tool JSON fragments against the SDK's final parsed object."""
    if not item.id or not item.name:
        raise ModelError(
            "invalid_stream",
            "Anthropic 工具调用缺少标识或名称",
            call_id=context.call_id,
        )
    serialized = context.arguments.get(index, "")
    if serialized:
        try:
            parsed = json.loads(serialized)
        except json.JSONDecodeError:
            raise ModelError(
                "invalid_stream",
                "Anthropic 工具参数不是有效 JSON",
                call_id=context.call_id,
            ) from None
        if parsed != item.input:
            raise ModelError(
                "invalid_stream",
                "Anthropic 工具参数片段与最终对象不匹配",
                call_id=context.call_id,
            )
    else:
        serialized = json.dumps(item.input, ensure_ascii=False, separators=(",", ":"))
    return ToolCall(id=item.id, name=item.name, arguments=serialized)


def _validate_tool_stop(
    stop: str, content: list[Text | Thinking | ToolCall], call_id: str
) -> None:
    """Require complete tool blocks to agree with the supplier stop reason."""
    complete = stop not in _INCOMPLETE_STOPS
    has_calls = any(isinstance(block, ToolCall) for block in content)
    if complete and ((stop == "tool_use") != has_calls):
        raise ModelError(
            "invalid_stream", "Anthropic 工具调用与结束原因不一致", call_id=call_id
        )


def _incomplete_blocks(
    content: list[Text | Thinking | ToolCall],
) -> list[Text | Thinking]:
    """Remove executable tools and non-replayable reasoning from truncated turns."""
    return [
        block.model_copy(update={"signature": None})
        if isinstance(block, Thinking)
        else block
        for block in content
        if not isinstance(block, ToolCall)
    ]


def _thinking_config(request: GenerationRequest) -> dict[str, Any] | None:
    """Resolve neutral reasoning into Anthropic's explicit thinking block."""
    options = request.provider_options
    value = options.get("thinking")
    if value is None:
        value = options.get("reasoning")
    if isinstance(value, bool):
        value = {"enabled": value}
    if isinstance(value, int):
        value = {"budget_tokens": value}
    if isinstance(value, dict):
        config = dict(value)
    elif request.reasoning_level is not None:
        config = {"budget_tokens": _THINKING_BUDGETS[request.reasoning_level]}
    else:
        return None
    enabled = config.get("enabled", True)
    if enabled is False:
        return None
    budget = config.get("budget_tokens", 1024)
    if not isinstance(budget, int) or budget < 1:
        raise ModelError("unsupported_option", "Anthropic thinking budget 无效")
    if request.max_output_tokens is not None and budget >= request.max_output_tokens:
        raise ModelError(
            "unsupported_option",
            "Anthropic thinking budget 必须小于 max_output_tokens",
        )
    result: dict[str, Any] = {"type": "enabled", "budget_tokens": budget}
    display = config.get("display")
    if isinstance(display, str):
        result["display"] = display
    return result


def _apply_cache_control(
    parameters: dict[str, Any], request: GenerationRequest
) -> None:
    """Add Anthropic cache breakpoints at stable prompt boundaries."""
    if request.compat.cache_control_format != "anthropic":
        return
    cache: dict[str, Any] = {"type": "ephemeral"}
    if request.cache_retention == "long":
        cache["ttl"] = "1h"
    tools = parameters.get("tools")
    if isinstance(tools, list) and tools:
        tools[-1]["cache_control"] = cache
    system = parameters.get("system")
    if isinstance(system, list) and system:
        system[-1]["cache_control"] = cache
    messages = parameters.get("messages")
    if not isinstance(messages, list):
        return
    for message in reversed(messages):
        content = message.get("content")
        if message.get("role") not in {"user", "assistant"} or not isinstance(
            content, list
        ):
            continue
        for block in reversed(content):
            if isinstance(block, dict) and block.get("type") not in {
                "thinking",
                "redacted_thinking",
            }:
                block["cache_control"] = cache
                return


def _usage(usage: Any) -> Usage:
    """Normalize Anthropic token categories without losing cache cost inputs."""
    cache_creation = usage.cache_creation_input_tokens
    cache_read = usage.cache_read_input_tokens
    input_tokens = usage.input_tokens + (cache_creation or 0) + (cache_read or 0)
    return Usage(
        input_tokens=input_tokens,
        output_tokens=usage.output_tokens,
        cached_input_tokens=cache_read,
        cache_creation_input_tokens=cache_creation,
        reasoning_tokens=(
            usage.output_tokens_details.thinking_tokens
            if usage.output_tokens_details
            else None
        ),
    )
