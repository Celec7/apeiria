"""Translate Chat Completions streams without exposing or executing SDK values."""

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, cast

from openai import APIError, AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from apeiria.models.generation.transcript import tool_result_text, transform
from apeiria.models.protocols.errors import model_error
from apeiria.models.types import (
    AssistantMessage,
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
    WireCompat,
)


def _messages(
    request: GenerationRequest, model: str
) -> list[ChatCompletionMessageParam]:
    """Convert transformed transcript turns into Chat Completions messages."""
    value = transform(request, "chat_completions", model)
    result: list[dict[str, Any]] = []
    previous_was_tool = False
    for message in value.messages:
        if (
            previous_was_tool
            and value.compat.requires_assistant_after_tool_result
            and not isinstance(message, AssistantMessage)
        ):
            result.append({"role": "assistant", "content": ""})
        result.extend(_message(message, value.compat))
        previous_was_tool = isinstance(message, ToolResultMessage)
    return cast("list[ChatCompletionMessageParam]", result)


def _message(message: Any, compat: WireCompat) -> list[dict[str, Any]]:
    """Translate one transcript turn without inventing unsupported content."""
    if isinstance(message, SystemMessage):
        blocks = (
            (Text(text=message.content),)
            if isinstance(message.content, str)
            else message.content
        )
        return [
            {
                "role": "developer" if compat.supports_developer_role else "system",
                "content": [{"type": "text", "text": block.text} for block in blocks],
            }
        ]
    if isinstance(message, UserMessage):
        return [
            {
                "role": "user",
                "content": [_user_block(block) for block in message.content],
            }
        ]
    if isinstance(message, ToolResultMessage):
        value: dict[str, Any] = {
            "role": "tool",
            "tool_call_id": message.tool_call_id,
            "content": tool_result_text(message),
        }
        if compat.requires_tool_result_name:
            value["name"] = message.tool_name
        return [value]
    if isinstance(message, AssistantMessage):
        return _assistant_message(message, compat)
    reason = "当前 Chat Completions 路径不能无损表示此内容块和角色"
    raise ModelError("unsupported_content", reason)


def _assistant_message(
    message: AssistantMessage, compat: WireCompat
) -> list[dict[str, Any]]:
    """Render assistant text, replayable reasoning and tool calls."""
    content: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    reasoning: list[str] = []
    for block in message.content:
        if isinstance(block, Text):
            content.append({"type": "text", "text": block.text})
        elif isinstance(block, ToolCall):
            calls.append(
                {
                    "id": block.id,
                    "type": "function",
                    "function": {
                        "name": block.name,
                        "arguments": block.arguments,
                    },
                }
            )
        elif (
            isinstance(block, Thinking)
            and compat.reasoning_format == "reasoning_content"
            and not block.redacted
        ):
            reasoning.append(block.text)
    value = {"role": "assistant", "content": content or None}
    if reasoning:
        value["reasoning_content"] = "".join(reasoning)
    if calls:
        value["tool_calls"] = calls
    if (
        compat.requires_non_null_assistant_content
        and value["content"] is None
        and not calls
    ):
        value["content"] = ""
    return [value] if value["content"] is not None or calls or reasoning else []


def _user_block(block: Text | Image) -> dict[str, Any]:
    """Render one user content block in the Chat Completions shape."""
    if isinstance(block, Text):
        return {"type": "text", "text": block.text}
    return {"type": "image_url", "image_url": {"url": block.url}}


def _options(request: GenerationRequest) -> dict[str, Any]:
    """Encode only explicitly supplied options and immutable tool schemas."""
    options: dict[str, Any] = {}
    if request.max_output_tokens is not None:
        options[request.compat.max_tokens_field] = request.max_output_tokens
    if request.temperature is not None:
        options["temperature"] = request.temperature
    if request.json_schema is not None:
        options["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "structured_output",
                "strict": True,
                "schema": request.json_schema,
            },
        }
    elif request.json_output:
        options["response_format"] = {"type": "json_object"}
    if request.tools:
        options["tools"] = cast(
            "list[ChatCompletionToolParam]",
            [
                {"type": "function", "function": tool.model_dump()}
                for tool in request.tools
            ],
        )
    if request.compat.supports_reasoning_effort and request.reasoning_level is not None:
        effort = request.provider_options.get("reasoning", request.reasoning_level)
        if isinstance(effort, str):
            options["reasoning_effort"] = effort
    _cache_options(request, options)
    return options


def _cache_options(request: GenerationRequest, options: dict[str, Any]) -> None:
    """Apply cache routing only when the configured endpoint supports it."""
    if request.session_id is not None and request.compat.prompt_cache_key_mode in {
        "prompt_cache_key",
        "prompt_cache_options",
    }:
        options["prompt_cache_key"] = request.session_id
    if (
        request.compat.supports_prompt_cache_retention
        and request.cache_retention != "none"
    ):
        options["prompt_cache_retention"] = (
            "24h" if request.cache_retention == "long" else "in_memory"
        )


class Chat:
    """Own one lazy-created asynchronous SDK client and its upstream streams."""

    def __init__(self, base_url: str, key: str) -> None:
        """Create a client only after service admission, with SDK retries disabled."""
        self._client = AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0)

    async def close(self) -> None:
        """Release the asynchronous connection pool before the event loop exits."""
        await self._client.close()

    async def stream(
        self, request: GenerationRequest, model: str, call_id: str
    ) -> AsyncGenerator[GenerationDelta | GenerationResult]:
        """Yield fragments and one assembled result, closing every upstream stream."""
        options = _options(request)
        try:
            async with await self._client.chat.completions.create(
                model=model,
                messages=_messages(request, model),
                stream=True,
                stream_options={"include_usage": True},
                timeout=min(request.timeout, 60),
                **options,
            ) as response:
                async for event in self._consume(
                    response,
                    call_id,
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
        *,
        provider: str,
        model: str,
    ) -> AsyncIterator[GenerationDelta | GenerationResult]:
        """Consume one SDK response while preserving logical content order."""
        assembly = _Assembly(
            call_id,
            response.response.headers.get("x-request-id"),
            provider=provider,
            model=model,
        )
        async for chunk in response:
            if chunk.usage is not None:
                details = chunk.usage.prompt_tokens_details
                completion = chunk.usage.completion_tokens_details
                assembly.usage = Usage(
                    input_tokens=chunk.usage.prompt_tokens,
                    output_tokens=chunk.usage.completion_tokens,
                    cached_input_tokens=details.cached_tokens if details else None,
                    cache_creation_input_tokens=(
                        getattr(details, "cache_write_tokens", None)
                        if details
                        else None
                    ),
                    reasoning_tokens=completion.reasoning_tokens
                    if completion
                    else None,
                )
            for choice in chunk.choices:
                for event in assembly.accept(choice):
                    yield event
        yield assembly.result()


class _Assembly:
    """Own provisional stream fragments until the supplier supplies a valid terminal."""

    def __init__(
        self,
        call_id: str,
        request_id: str | None,
        *,
        provider: str,
        model: str,
    ) -> None:
        """Keep text blocks and tool positions separate until calls are complete."""
        self.call_id = call_id
        self.request_id = request_id
        self.provider = provider
        self.model = model
        self.blocks: list[Text | Thinking | int] = []
        self.tools: dict[int, dict[str, str]] = {}
        self.usage = Usage()
        self.finish: str | None = None

    def accept(self, choice: Any) -> list[GenerationDelta]:
        """Accept one choice, retaining fragments in the order actually observed."""
        if choice.index != 0 or self.finish is not None:
            reason = "模型返回了不支持的多候选或结束后的内容"
            raise ModelError("invalid_stream", reason, call_id=self.call_id)
        events = []
        delta = choice.delta
        if delta.content:
            self._block(Text(text=delta.content))
            events.append(GenerationDelta(kind="text", text=delta.content))
        reasoning = (delta.model_extra or {}).get("reasoning_content")
        if isinstance(reasoning, str) and reasoning:
            self._block(Thinking(text=reasoning))
            events.append(GenerationDelta(kind="reasoning", text=reasoning))
        for tool in delta.tool_calls or []:
            if tool.index not in self.tools:
                self.tools[tool.index] = {"id": "", "name": "", "arguments": ""}
                self.blocks.append(tool.index)
            value = self.tools[tool.index]
            value["id"] += tool.id or ""
            if tool.function:
                value["name"] += tool.function.name or ""
                value["arguments"] += tool.function.arguments or ""
            events.append(
                GenerationDelta(
                    kind="tool_arguments",
                    index=tool.index,
                    call_id=tool.id,
                    name=tool.function.name if tool.function else None,
                    text=(tool.function.arguments or "") if tool.function else "",
                )
            )
        self.finish = choice.finish_reason
        return events

    def _block(self, block: Text | Thinking) -> None:
        """Join only adjacent blocks of the same logical content kind."""
        previous = self.blocks[-1] if self.blocks else None
        if isinstance(previous, (Text, Thinking)) and type(previous) is type(block):
            self.blocks[-1] = type(block)(text=previous.text + block.text)
        else:
            self.blocks.append(block)

    def result(self) -> GenerationResult:
        """Reject missing terminals and prevent truncated calls becoming executable."""
        if self.finish not in {"stop", "tool_calls", "length", "content_filter"}:
            reason = "模型流未包含有效终态，部分输出不能作为完整结果执行"
            raise ModelError("incomplete_stream", reason, call_id=self.call_id)
        if self.finish == "tool_calls":
            if (
                not self.tools
                or sorted(self.tools) != list(range(len(self.tools)))
                or any(
                    not value["id"] or not value["name"]
                    for value in self.tools.values()
                )
            ):
                reason = "模型工具调用缺少标识、名称或连续顺序"
                raise ModelError("invalid_stream", reason, call_id=self.call_id)
        elif self.tools and self.finish == "stop":
            reason = "模型工具调用缺少对应结束原因"
            raise ModelError("invalid_stream", reason, call_id=self.call_id)
        blocks = tuple(
            ToolCall(
                id=self.tools[block]["id"],
                name=self.tools[block]["name"],
                arguments=self.tools[block]["arguments"],
            )
            if isinstance(block, int)
            else block
            for block in self.blocks
            if not isinstance(block, int) or self.finish == "tool_calls"
        )
        return GenerationResult(
            call_id=self.call_id,
            message=AssistantMessage(
                content=blocks,
                provider=self.provider,
                api="chat_completions",
                model=self.model,
                response_id=self.request_id,
            ),
            finish="truncated"
            if self.finish == "length"
            else "filtered"
            if self.finish == "content_filter"
            else "complete",
            usage=self.usage,
            request_id=self.request_id,
        )
