"""Provide a local HTTP endpoint for model provider tests."""

import asyncio
import json
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any

import pytest


def sse(*chunks: dict) -> bytes:
    """Encode exact SDK-compatible server-sent event frames."""
    return (
        b"".join(b"data: " + json.dumps(chunk).encode() + b"\n\n" for chunk in chunks)
        + b"data: [DONE]\n\n"
    )


def chunk(delta=None, finish=None, *, usage=None) -> dict:
    """Build one native chat completion chunk."""
    value = {
        "id": "completion",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "fixture",
        "choices": [],
    }
    if delta is not None or finish is not None:
        value["choices"] = [{"index": 0, "delta": delta or {}, "finish_reason": finish}]
    if usage is not None:
        value["usage"] = usage
    return value


def answer(text="not-in-ledger") -> bytes:
    """Build a completed stream with separately reported token usage."""
    return sse(
        chunk({"content": text}),
        chunk(finish="stop"),
        chunk(usage={"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}),
    )


@dataclass
class Reply:
    """Describe the response owned by one fixture HTTP connection."""

    body: bytes
    status: int = 200
    headers: dict = field(default_factory=dict)
    stalled: bool = False


class CapturedRequests(list[dict[str, Any]]):
    """Keep request bodies and paths sent to the local SDK endpoint."""

    def __init__(self) -> None:
        """Initialize request storage and its request-arrival signal."""
        super().__init__()
        self.paths: list[str] = []
        self.started = asyncio.Event()

    def append(self, item: dict[str, Any]) -> None:
        """Signal that one actual HTTP request reached the endpoint."""
        super().append(item)
        self.started.set()


@pytest.fixture
async def endpoint() -> AsyncGenerator:
    """Own an ephemeral listener and wait for fixture connections to close."""
    replies = deque()
    requests = CapturedRequests()
    connections = set()
    disconnected = asyncio.Event()

    async def handle(reader, writer):
        """Capture one SDK request and serve its deterministic reply."""
        task = asyncio.current_task()
        connections.add(task)
        try:
            raw = await reader.readuntil(b"\r\n\r\n")
            lines = raw.decode().split("\r\n")
            headers = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
            body = await reader.readexactly(int(headers.get("Content-Length", 0)))
            requests.append(json.loads(body))
            requests.paths.append(lines[0].split()[1])
            reply = replies.popleft()
            fields = {
                "Content-Type": "text/event-stream"
                if reply.status == 200
                else "application/json",
                "Connection": "close",
                **reply.headers,
            }
            if not reply.stalled:
                fields["Content-Length"] = str(len(reply.body))
            wire = (
                f"HTTP/1.1 {reply.status} Reply\r\n"
                + "".join(f"{key}: {value}\r\n" for key, value in fields.items())
                + "\r\n"
            )
            writer.write(wire.encode() + reply.body)
            await writer.drain()
            if reply.stalled:
                await reader.read()
                disconnected.set()
        finally:
            writer.close()
            await writer.wait_closed()
            connections.remove(task)

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/v1/", replies, requests, disconnected
    finally:
        server.close()
        await server.wait_closed()
        for task in tuple(connections):
            task.cancel()
        await asyncio.gather(*tuple(connections), return_exceptions=True)
