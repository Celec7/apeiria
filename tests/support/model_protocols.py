"""Build provider protocol streams used by Models tests."""

import json
from typing import Any

from tests.support.models import (
    endpoint as endpoint,
)


def responses_sse(*events: dict) -> bytes:
    """Encode semantic Responses events for the installed official SDK."""
    return (
        b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
        + b"data: [DONE]\n\n"
    )


def anthropic_sse(*events: dict) -> bytes:
    """Encode named Anthropic events for the installed official SDK."""
    return b"".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
        for event in events
    )


def anthropic_text_reply(text: str, stop_reason: str) -> bytes:
    """Build one complete Anthropic text stream with a selected stop reason."""
    return anthropic_sse(
        {
            "type": "message_start",
            "message": {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-fixture",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 2, "output_tokens": 1},
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": text},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 1},
        },
        {"type": "message_stop"},
    )


def response_event(kind: str, sequence: int, **fields: Any) -> dict:
    """Build one typed Responses event with its required sequence number."""
    return {"type": kind, "sequence_number": sequence, **fields}


def response_output(
    *items: dict,
    status: str = "completed",
    usage: dict | None = None,
    incomplete_reason: str | None = None,
) -> dict:
    """Build the terminal Responses object with the SDK's required fields."""
    value = {
        "id": "response_fixture",
        "created_at": 1,
        "model": "fixture",
        "object": "response",
        "output": list(items),
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "status": status,
        "usage": usage,
    }
    if incomplete_reason:
        value["incomplete_details"] = {"reason": incomplete_reason}
    return value


def completed_response(text: str) -> bytes:
    """Build a completed Responses text stream with a terminal object."""
    return responses_sse(
        response_event(
            "response.output_text.delta",
            0,
            output_index=0,
            content_index=0,
            item_id="msg_1",
            delta=text,
        ),
        response_event(
            "response.completed",
            1,
            response=response_output(
                {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {"type": "output_text", "text": text, "annotations": []}
                    ],
                }
            ),
        ),
    )
