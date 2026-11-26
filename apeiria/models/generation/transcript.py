"""Normalize and transform provider-neutral model transcripts.

The durable transcript is deliberately independent from any one wire format.
Adapters call :func:`transform` once before rendering so system placement,
tool-call pairing and foreign reasoning are resolved in one place.
"""

import hashlib
import json
import re
from collections.abc import Iterable

from apeiria.models.types import (
    AssistantMessage,
    Continuation,
    GenerationRequest,
    SystemMessage,
    Text,
    Thinking,
    ToolCall,
    ToolResultMessage,
    TranscriptMessage,
    WireCompat,
    WireProtocol,
)

_SYNTHETIC_RESULT = "Tool call did not produce a result."
_TOOL_ID_LIMIT = 64
_TOOL_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TOOL_ID_INVALID = re.compile(r"[^A-Za-z0-9_-]")


def default_compat(protocol: WireProtocol) -> WireCompat:
    """Return conservative defaults for one wire protocol."""
    if protocol == "anthropic_messages":
        return WireCompat(
            supports_mid_convo_system=False,
            supports_developer_role=False,
            max_tokens_field="max_tokens",
            cache_control_format="none",
            prompt_cache_key_mode="none",
        )
    if protocol == "responses":
        return WireCompat(
            supports_mid_convo_system=True,
            supports_developer_role=False,
            max_tokens_field="max_completion_tokens",
            prompt_cache_key_mode="prompt_cache_key",
        )
    return WireCompat(
        supports_mid_convo_system=True,
        supports_developer_role=False,
        max_tokens_field="max_completion_tokens",
        prompt_cache_key_mode="prompt_cache_key",
    )


def resolve_compat(
    protocol: WireProtocol,
    supplier: WireCompat | None,
    model: WireCompat | None,
) -> WireCompat:
    """Overlay explicitly configured compatibility onto protocol defaults."""
    values = default_compat(protocol).model_dump()
    for source in (supplier, model):
        if source is not None:
            values.update(source.model_dump(exclude_unset=True))
    return WireCompat.model_validate(values)


def encode_signature(continuation: Continuation) -> str:
    """Encode opaque continuation state for a provider-native thinking block."""
    return json.dumps(
        continuation.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def decode_signature(signature: str | None) -> Continuation | None:
    """Decode a signature without accepting arbitrary provider-shaped content."""
    if not signature:
        return None
    try:
        value = json.loads(signature)
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict):
        return None
    try:
        return Continuation.model_validate(value)
    except ValueError:
        return None


def content_text(content: Iterable[Text]) -> str:
    """Join ordered text blocks without inventing separator semantics."""
    return "".join(block.text for block in content)


def _system_text_blocks(content: str | tuple[Text, ...]) -> tuple[Text, ...]:
    """Normalize system content to ordered text blocks for collapsed prompts."""
    return (Text(text=content),) if isinstance(content, str) else content


def tool_result_text(message: ToolResultMessage) -> str:
    """Render text and explicit image fallback for protocols without image outputs."""
    parts: list[str] = []
    for block in message.content:
        if isinstance(block, Text):
            parts.append(block.text)
        elif block.url.startswith("data:"):
            parts.append("[image omitted: inline data]")
        else:
            parts.append(f"[image: {block.url[:512]}]")
    return "".join(parts)


def transform(  # noqa: C901 - one ordered pass owns system/tool/reasoning rules.
    request: GenerationRequest, api: WireProtocol, model: str | None = None
) -> GenerationRequest:
    """Resolve identity, system placement and tool-result pairing for one API."""
    target_model = model or request.model.model
    messages: list[TranscriptMessage] = []
    pending: list[ToolCall] = []
    buffered_system: list[SystemMessage] = []
    for message in request.messages:
        if isinstance(message, SystemMessage):
            if pending:
                buffered_system.append(message)
            else:
                messages.append(message)
            continue
        if isinstance(message, AssistantMessage):
            if pending:
                messages.extend(_synthetic_results(pending))
                pending = []
                messages.extend(buffered_system)
                buffered_system = []
            filtered = _filter_identity(message, request, api, target_model)
            messages.append(filtered)
            pending = [
                block for block in filtered.content if isinstance(block, ToolCall)
            ]
            continue
        if isinstance(message, ToolResultMessage):
            messages.append(message)
            pending = [call for call in pending if call.id != message.tool_call_id]
            if not pending:
                messages.extend(buffered_system)
                buffered_system = []
            continue
        if pending:
            messages.extend(_synthetic_results(pending))
            pending = []
            messages.extend(buffered_system)
            buffered_system = []
        messages.append(message)
    if pending:
        messages.extend(_synthetic_results(pending))
    messages.extend(buffered_system)
    messages = _normalize_tool_call_ids(messages)
    if not request.compat.supports_mid_convo_system:
        messages = _collapse_system_messages(messages)
    return request.model_copy(update={"messages": tuple(messages)})


def _filter_identity(
    message: AssistantMessage,
    request: GenerationRequest,
    api: WireProtocol,
    model: str,
) -> AssistantMessage:
    """Drop reasoning that a different provider, API or model cannot replay."""
    same = (
        (not message.provider or message.provider == request.model.supplier)
        and (not message.api or message.api == api)
        and (not message.model or message.model == model)
    )
    if same:
        return message
    return message.model_copy(
        update={
            "content": tuple(
                block for block in message.content if not isinstance(block, Thinking)
            )
        }
    )


def _synthetic_results(calls: Iterable[ToolCall]) -> list[ToolResultMessage]:
    """Close orphaned calls with a visible error result instead of dropping them."""
    return [
        ToolResultMessage(
            tool_call_id=call.id,
            tool_name=call.name,
            content=(Text(text=_SYNTHETIC_RESULT),),
            is_error=True,
        )
        for call in calls
    ]


def _normalize_tool_call_ids(  # noqa: C901 - one ordered mapping owns collisions.
    messages: list[TranscriptMessage],
) -> list[TranscriptMessage]:
    """Keep a stable cross-protocol call id while satisfying wire character limits."""
    originals = tuple(
        dict.fromkeys(
            block.id
            for message in messages
            if isinstance(message, AssistantMessage)
            for block in message.content
            if isinstance(block, ToolCall)
        )
    ) + tuple(
        dict.fromkeys(
            message.tool_call_id
            for message in messages
            if isinstance(message, ToolResultMessage)
        )
    )
    ordered = tuple(dict.fromkeys(originals))
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for value in ordered:
        if _TOOL_ID_PATTERN.fullmatch(value):
            mapping[value] = value
            used.add(value)
    for value in ordered:
        if value in mapping:
            continue
        sanitized = _TOOL_ID_INVALID.sub("_", value)[:_TOOL_ID_LIMIT] or "call"
        candidate = sanitized
        if candidate in used:
            digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
            for size in (8, 16, 32, 64):
                suffix = f"_{digest[:size]}"
                candidate = f"{sanitized[: _TOOL_ID_LIMIT - len(suffix)]}{suffix}"
                if candidate not in used:
                    break
        mapping[value] = candidate
        used.add(candidate)
    if mapping == {value: value for value in ordered}:
        return messages
    result: list[TranscriptMessage] = []
    for message in messages:
        if isinstance(message, AssistantMessage):
            result.append(
                message.model_copy(
                    update={
                        "content": tuple(
                            block.model_copy(update={"id": mapping[block.id]})
                            if isinstance(block, ToolCall)
                            else block
                            for block in message.content
                        )
                    }
                )
            )
        elif isinstance(message, ToolResultMessage):
            result.append(
                message.model_copy(
                    update={"tool_call_id": mapping[message.tool_call_id]}
                )
            )
        else:
            result.append(message)
    return result


def _collapse_system_messages(
    messages: list[TranscriptMessage],
) -> list[TranscriptMessage]:
    """Move all system text to a single prefix for APIs without mid-turn system."""
    systems = [message for message in messages if isinstance(message, SystemMessage)]
    if not systems:
        return messages
    blocks: list[Text] = []
    sections: dict[str, str | None] = {}
    for system in systems:
        blocks.extend(_system_text_blocks(system.content))
        if system.sections:
            sections.update(system.sections)
    collapsed = SystemMessage(
        content=tuple(blocks),
        sections=sections or None,
        created_at_ms=min(system.created_at_ms for system in systems),
    )
    return [
        collapsed,
        *(message for message in messages if not isinstance(message, SystemMessage)),
    ]
