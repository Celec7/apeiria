"""Verify model catalog, protocols, retry, ledger and settings."""

import json

import pytest

from apeiria.models import (
    AssistantMessage,
    GenerationRequest,
    ModelError,
    ModelRef,
    Text,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from apeiria.models.generation.transcript import transform
from tests.core.models.support import call as _call
from tests.support.model_protocols import anthropic_text_reply
from tests.support.model_service import request, service
from tests.support.models import Reply
from tests.support.models import endpoint as endpoint


def test_protocol_transcript_golden() -> None:
    """Normalize wire-unsafe tool identities and pair every result."""
    request = GenerationRequest(
        model=ModelRef(supplier="local", model="selected"),
        messages=(
            UserMessage(content=(Text(text="question"),)),
            AssistantMessage(
                content=(
                    ToolCall(id="bad/id:one", name="first", arguments="{}"),
                    ToolCall(id="bad/id:two", name="second", arguments="{}"),
                )
            ),
            ToolResultMessage(
                tool_call_id="bad/id:one",
                tool_name="first",
                content=(Text(text="one"),),
            ),
            ToolResultMessage(
                tool_call_id="bad/id:two",
                tool_name="second",
                content=(Text(text="two"),),
            ),
        ),
        caller="test.plugin",
        purpose="translate",
    )
    normalized = transform(request, "chat_completions", "fixture")
    assistant = normalized.messages[1]
    assert isinstance(assistant, AssistantMessage)
    calls = tuple(block for block in assistant.content if isinstance(block, ToolCall))
    assert len({call.id for call in calls}) == 2
    assert all(call.id == call.id.replace("/", "_").replace(":", "_") for call in calls)
    results = normalized.messages[2:]
    assert tuple(result.tool_call_id for result in results) == tuple(
        call.id for call in calls
    )
    assert transform(normalized, "chat_completions", "fixture").messages == (
        normalized.messages
    )


@pytest.mark.slow
@pytest.mark.parametrize(
    "status,code",
    [(500, "server_error"), (429, "insufficient_quota"), (401, "invalid_api_key")],
)
async def test_provider_errors_are_sanitized_and_not_retried(
    tmp_path, endpoint, status, code
) -> None:
    """Keep supplier response bodies out of the public error and ledger."""
    url, replies, requests, _ = endpoint
    replies.append(
        Reply(
            body=json.dumps(
                {"error": {"message": "secret-upstream-error", "code": code}}
            ).encode(),
            status=status,
        )
    )
    async with service(tmp_path, url) as (models, _):
        with pytest.raises(ModelError) as error:
            await models.generate(request())
        assert len(requests) == 1
        assert "secret-upstream-error" not in str(error.value)
        assert (await _call(models, error.value.call_id)).error_code in {
            "supplier_error",
            "quota",
            "authentication",
        }


@pytest.mark.slow
@pytest.mark.parametrize(
    ("stop_reason", "finish"),
    [("refusal", "filtered"), ("pause_turn", "truncated")],
)
async def test_anthropic_refusal_and_pause_are_not_full_answers(
    tmp_path, endpoint, stop_reason, finish
) -> None:
    """Map refusal and resumable pause to explicit terminal states."""
    url, replies, _, _ = endpoint
    replies.append(Reply(anthropic_text_reply("Response text.", stop_reason)))
    async with service(
        tmp_path,
        url,
        protocol="anthropic_messages",
        configured_output_tokens=64,
    ) as (models, _):
        result = await models.generate(request())
        assert result.finish == finish
        assert result.message.content == (Text(text="Response text."),)
