"""Mint and verify the short-lived token used by the update status page."""

import hashlib
import hmac
import secrets
import time

TOKEN_TTL_SECONDS = 10 * 60
TOKEN_BYTES = 32


def digest(token: str) -> str:
    """Return the only persisted form of a status token."""
    return hashlib.sha256(token.encode()).hexdigest()


def mint(now: float | None = None) -> tuple[str, str, float]:
    """Return a new token, its digest, and the absolute expiry timestamp."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    created = time.time() if now is None else now
    return token, digest(token), created + TOKEN_TTL_SECONDS


def matches(token: str | None, expected: str, *, expires_at: float) -> bool:
    """Check the digest and wall-clock TTL without leaking which check failed."""
    if not token or time.time() >= expires_at:
        return False
    return hmac.compare_digest(digest(token), expected)
