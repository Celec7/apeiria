"""Read and write the instance administrator's local credential file."""

import hashlib
import hmac
import secrets
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from apeiria.files import locked, write

__all__ = [
    "AdminCredentials",
    "AuthError",
    "derive_credentials",
    "read_credentials",
    "set_password",
    "verify",
]


class AuthError(ValueError):
    """Report unavailable credentials or a rejected credential change."""


class AdminCredentials(BaseModel):
    """Store one administrator identity with a salted password digest."""

    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=128)
    password_hash: str = Field(repr=False)


def read_credentials(path: Path) -> AdminCredentials:
    """Read administrator credentials without initializing them implicitly."""
    try:
        return AdminCredentials.model_validate_json(path.read_bytes())
    except (FileNotFoundError, ValidationError) as exc:
        message = "管理员凭据不可用，请运行 apeiria password 设置"
        raise AuthError(message) from exc


def derive_credentials(username: str, password: str) -> AdminCredentials:
    """Validate a password and derive one private, freshly salted credential."""
    if not 8 <= len(password) <= 1024:  # noqa: PLR2004
        message = "密码长度需要在 8 到 1024 个字符之间"
        raise AuthError(message)
    username = username.strip()
    if not username or len(username) > 128:  # noqa: PLR2004
        message = "管理员名称需要在 1 到 128 个字符之间"
        raise AuthError(message)
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1
    )
    return AdminCredentials(
        username=username, password_hash=f"scrypt${salt}${digest.hex()}"
    )


def set_password(path: Path, username: str, password: str, *, create: bool) -> None:
    """Create or replace administrator credentials with a freshly salted digest."""
    credentials = derive_credentials(username, password)
    with locked(path):
        try:
            write(path, credentials.model_dump_json().encode(), replace=not create)
        except FileExistsError as exc:
            message = "管理员凭据已存在，未覆盖"
            raise AuthError(message) from exc


def verify(credentials: AdminCredentials, username: str, password: str) -> bool:
    """Compare a password in constant time without accepting arbitrary hash costs."""
    if len(password) > 1024:  # noqa: PLR2004
        return False
    try:
        algorithm, salt, expected = credentials.password_hash.split("$")
        if algorithm != "scrypt" or len(salt) != 32 or len(expected) != 128:  # noqa: PLR2004
            raise ValueError  # noqa: TRY301
        actual = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1
        )
        matched = hmac.compare_digest(actual.hex(), expected)
        return (
            hmac.compare_digest(username.encode(), credentials.username.encode())
            and matched
        )
    except ValueError as exc:
        message = "管理员凭据损坏，请运行 apeiria password 重新设置"
        raise AuthError(message) from exc
