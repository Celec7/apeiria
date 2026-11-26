"""Own the instance administrator credentials and authentication."""

import asyncio
import hashlib
import hmac
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import delete

from apeiria.admin import (
    AdminCredentials,
    AuthError,
    derive_credentials,
    read_credentials,
    verify,
)
from apeiria.db import Database
from apeiria.db.models import SessionRow
from apeiria.files import locked, write
from apeiria.lifecycle import settle

SESSION_SECONDS = 12 * 60 * 60


class InvalidCredentialsError(AuthError):
    """Reject credentials or a session without disclosing which field differed."""


class LoginLimitError(AuthError):
    """Reject excessive login attempts within the current process."""


class Auth:
    """Own session persistence and bounded login throttling for one instance."""

    def __init__(
        self,
        database: Database,
        path: Path,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind credentials, database access, and the session expiry clock."""
        self._database = database
        self._path = path
        self._clock = clock
        self._attempts: OrderedDict[str, deque[float]] = OrderedDict()

    async def login(self, username: str, password: str, peer: str) -> str:
        """Verify credentials and persist only a digest of a new session token."""
        self._check_limit(peer)
        credentials = read_credentials(self._path)
        if not await asyncio.to_thread(verify, credentials, username, password):
            message = "用户名或密码不正确"
            raise InvalidCredentialsError(message)
        token = secrets.token_urlsafe(32)
        now = int(self._clock())
        async with self._database.gate.write() as session:
            await session.execute(
                delete(SessionRow).where(SessionRow.expires_at <= now)
            )
            session.add(
                SessionRow(
                    token_hash=_token_hash(token),
                    credential_hash=_credential_hash(credentials),
                    expires_at=now + SESSION_SECONDS,
                )
            )
        return token

    async def authenticate(self, token: str | None) -> str:
        """Return the administrator name for a live session and credential version."""
        expected = await self._session_hash(token)
        credentials = read_credentials(self._path)
        if not hmac.compare_digest(expected, _credential_hash(credentials)):
            message = "登录已失效，请重新登录"
            raise InvalidCredentialsError(message)
        return credentials.username

    async def _session_hash(self, token: str | None) -> str:
        """Return a detached credential binding for a live, unexpired session."""
        if not token or len(token) > 128:  # noqa: PLR2004
            message = "请先登录"
            raise InvalidCredentialsError(message)
        async with self._database.gate.read() as session:
            row = await session.get(SessionRow, _token_hash(token))
            if row is None or row.expires_at <= int(self._clock()):
                message = "登录已失效，请重新登录"
                raise InvalidCredentialsError(message)
            return row.credential_hash

    async def change_password(
        self, token: str | None, old: str, new: str, peer: str
    ) -> None:
        """Verify and replace credentials under one lock, revoking all old sessions."""
        self._check_limit("password:" + peer)
        expected = await self._session_hash(token)

        def replace() -> None:
            """Refuse concurrent credential changes before deriving the new digest."""
            with locked(self._path):
                current = read_credentials(self._path)
                if not hmac.compare_digest(expected, _credential_hash(current)):
                    message = "登录已失效，请重新登录"
                    raise InvalidCredentialsError(message)
                if not verify(current, current.username, old):
                    message = "原密码不正确"
                    raise AuthError(message)
                credentials = derive_credentials(current.username, new)
                write(self._path, credentials.model_dump_json().encode(), replace=True)

        worker = asyncio.create_task(asyncio.to_thread(replace))
        await settle(worker)

    async def logout(self, token: str | None) -> None:
        """Revoke a session if its cookie is present."""
        if token:
            async with self._database.gate.write() as session:
                await session.execute(
                    delete(SessionRow).where(
                        SessionRow.token_hash == _token_hash(token)
                    )
                )

    def _check_limit(self, peer: str) -> None:
        """Bound login attempts without creating unbounded per-client state."""
        now = self._clock()
        attempts = self._attempts.setdefault(peer, deque())
        self._attempts.move_to_end(peer)
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 5:  # noqa: PLR2004
            message = "登录尝试过多，请稍后重试"
            raise LoginLimitError(message)
        attempts.append(now)
        while len(self._attempts) > 1024:  # noqa: PLR2004
            self._attempts.popitem(last=False)


def _credential_hash(credentials: AdminCredentials) -> str:
    """Bind sessions to both the administrator name and password digest."""
    return hashlib.sha256(credentials.model_dump_json().encode()).hexdigest()


def _token_hash(token: str) -> str:
    """Hash an untrusted opaque token before querying persisted sessions."""
    return hashlib.sha256(token.encode()).hexdigest()
