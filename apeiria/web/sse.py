"""Encode finite, resumable SSE responses and settle their owned iterators."""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass

from starlette.responses import StreamingResponse
from starlette.types import Message, Receive, Scope, Send

from apeiria.lifecycle import settle


@dataclass(frozen=True)
class Event:
    """Describe one protocol event with an optional persistent recovery cursor."""

    name: str
    data: object
    id: str | None = None


class EventStream(StreamingResponse):
    """Own an encoded iterator through transport failures and disconnects."""

    def __init__(
        self, events: AsyncGenerator[bytes], *, send_timeout_seconds: float = 5
    ) -> None:
        """Bound individual writes so a stalled client cannot retain a response."""
        if send_timeout_seconds <= 0:
            message = "SSE send timeout must be positive"
            raise ValueError(message)
        self._events = events
        self._send_timeout = send_timeout_seconds
        super().__init__(
            events,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def stream_response(self, send: Send) -> None:
        """Stop blocked transport writes without buffering additional owner facts."""

        async def bounded_send(message: Message) -> None:
            """Let timeout abort the transport and preserve the last client cursor."""
            async with asyncio.timeout(self._send_timeout):
                await send(message)

        await super().stream_response(bounded_send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Close the iterator even when sending fails while it is suspended at yield."""
        try:
            await super().__call__(scope, receive, send)
        finally:
            await settle(asyncio.create_task(self._events.aclose()))


async def encode(
    source: AsyncGenerator[Event],
    *,
    authenticated: Callable[[], Awaitable[bool]],
    heartbeat_seconds: float = 5,
    duration_seconds: float = 20,
) -> AsyncGenerator[bytes]:
    """Emit events and heartbeats, then release the source on disconnect or expiry.

    Finite responses let the native server drain SSE connections before its
    lifespan shutdown. Browsers reconnect using persistent event identities;
    heartbeats and control events never advance the recovery cursor.
    """
    if heartbeat_seconds <= 0 or duration_seconds <= 0:
        message = "SSE heartbeat and response duration must be positive"
        raise ValueError(message)
    pending = asyncio.create_task(anext(source))
    loop = asyncio.get_running_loop()
    deadline = loop.time() + duration_seconds
    try:
        while loop.time() < deadline:
            done, _ = await asyncio.wait(
                [pending], timeout=min(heartbeat_seconds, deadline - loop.time())
            )
            if not await settle(asyncio.ensure_future(authenticated())):
                yield _encode(Event("session", {"detail": "会话不可用，请重新登录"}))
                return
            if not done:
                yield b": keepalive\n\n"
                continue
            try:
                event = pending.result()
            except StopAsyncIteration:
                return
            yield _encode(event)
            pending = asyncio.create_task(anext(source))
    finally:
        await settle(asyncio.create_task(_close(pending, source)))


def _encode(event: Event) -> bytes:
    """Serialize structured data without permitting SSE field injection."""
    if any(character in event.name + (event.id or "") for character in "\r\n"):
        message = "SSE event names and identities cannot contain newlines"
        raise ValueError(message)
    fields = [f"event: {event.name}"]
    if event.id is not None:
        fields.append(f"id: {event.id}")
    fields.append(f"data: {json.dumps(event.data, ensure_ascii=False)}")
    return ("\n".join(fields) + "\n\n").encode()


async def _close(pending: asyncio.Task[Event], source: AsyncGenerator[Event]) -> None:
    """Join the pending read before closing the underlying owner subscription."""
    pending.cancel()
    await asyncio.gather(pending, return_exceptions=True)
    await source.aclose()
