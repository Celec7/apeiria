"""Store versioned credentials independently from editable application settings."""

import json
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from apeiria.files import locked, write

__all__ = ["CredentialError", "Credentials"]

MAX_STORE_SIZE = 4 * 1024 * 1024
MAX_SECRET_SIZE = 65536


class CredentialError(ValueError):
    """Report unavailable credential material without including secret values."""


class Credentials:
    """Own an instance's encrypted values and separate authentication key.

    Construction and listing never generate key material. Callers must remove
    configuration and in-flight references before deleting a stored version.
    """

    def __init__(self, directory: Path) -> None:
        """Bind an instance directory without opening files or creating resources."""
        self._store = directory / "credentials.json"
        self._key = directory / "credentials.key"

    def put(self, value: str) -> str:
        """Persist a new immutable version and return its opaque reference.

        Existing versions remain readable when configuration publication fails.
        Missing or damaged keys never replace an existing encrypted store.
        """
        if not value or len(value.encode("utf-8")) > MAX_SECRET_SIZE:
            message = "凭据必须非空且不超过 64 KiB"
            raise CredentialError(message)
        with locked(self._store):
            values = self._load()
            cipher = self._cipher(create=not self._store.exists())
            for reference, token in values.items():
                self._decrypt(cipher, reference, token)
            identity = uuid4().hex
            payload = json.dumps({"id": identity, "value": value}).encode("utf-8")
            values[identity] = cipher.encrypt(payload).decode("ascii")
            self._save(values)
        return identity

    def get(self, reference: str) -> str:
        """Decrypt one version, rejecting missing, corrupted or rebound content."""
        with locked(self._store):
            values = self._load()
            if reference not in values:
                message = "凭据版本不存在，请重新设置对应密钥"
                raise CredentialError(message)
            cipher = self._cipher(create=False)
            return self._decrypt(cipher, reference, values[reference])

    def references(self) -> tuple[str, ...]:
        """List stored references without decrypting values or creating a key."""
        if not self._store.exists():
            return ()
        with locked(self._store):
            return tuple(sorted(self._load()))

    def delete(self, reference: str) -> None:
        """Remove an explicitly released version without changing other versions.

        The caller owns configuration and active-request reference checks.
        Repeating removal of an absent reference is safe.
        """
        if not self._store.exists():
            return
        with locked(self._store):
            values = self._load()
            if reference in values:
                del values[reference]
                self._save(values)

    def _cipher(self, *, create: bool) -> Fernet:
        """Read key material or create it only before the first store publication."""
        try:
            if not self._key.exists() and create:
                write(self._key, Fernet.generate_key(), replace=False)
            return Fernet(self._key.read_bytes())
        except (OSError, ValueError) as exc:
            message = "凭据主密钥不存在或损坏，请恢复匹配的备份，不会自动替换"
            raise CredentialError(message) from exc

    @staticmethod
    def _decrypt(cipher: Fernet, reference: str, token: str) -> str:
        """Authenticate both a ciphertext's secret and its immutable reference."""
        message = "凭据无法解密或内容损坏，请核对备份中的密文与主密钥"
        try:
            payload = json.loads(cipher.decrypt(token.encode("ascii")))
        except (InvalidToken, ValueError, UnicodeError) as exc:
            raise CredentialError(message) from exc
        if (
            not isinstance(payload, dict)
            or payload.get("id") != reference
            or not isinstance(payload.get("value"), str)
            or not payload["value"]
        ):
            raise CredentialError(message)
        return payload["value"]

    def _load(self) -> dict[str, str]:
        """Validate bounded ciphertext records without exposing their contents."""
        try:
            with self._store.open("rb") as handle:
                raw = handle.read(MAX_STORE_SIZE + 1)
        except FileNotFoundError:
            return {}
        message = "凭据库格式损坏，请恢复备份，不会覆盖原内容"
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError) as exc:
            raise CredentialError(message) from exc
        if (
            len(raw) > MAX_STORE_SIZE
            or not isinstance(payload, dict)
            or payload.get("version") != 1
            or not isinstance(values := payload.get("values"), dict)
            or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in values.items()
            )
        ):
            raise CredentialError(message)
        return values

    def _save(self, values: dict[str, str]) -> None:
        """Atomically replace private ciphertext without rewriting the key."""
        content = json.dumps({"version": 1, "values": values}).encode("utf-8")
        if len(content) > MAX_STORE_SIZE:
            message = "凭据库超过 4 MiB，请显式清理不再引用的凭据版本"
            raise CredentialError(message)
        write(self._store, content, replace=True)
