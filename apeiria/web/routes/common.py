"""Share bounded SSE cursor validation and session liveness probes."""

from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request

from apeiria.web.deps import runtime
from apeiria.web.routes.auth import authenticate

MAX_CURSOR = 2**63 - 1


def parse_cursor(value: str, *, maximum: int, error: str) -> int:
    """Parse one non-negative ASCII cursor within a signed 64-bit bound."""
    if (
        not value.isascii()
        or not value.isdecimal()
        or len(value) > len(str(maximum))
        or int(value) > maximum
    ):
        raise HTTPException(400, error)
    return int(value)


def session_probe(request: Request) -> Callable[[], Awaitable[bool]]:
    """Build the repeated open-stream check for administrator sessions."""

    async def authenticated() -> bool:
        try:
            await authenticate(runtime(request).auth, request)
        except HTTPException:
            return False
        return True

    return authenticated
