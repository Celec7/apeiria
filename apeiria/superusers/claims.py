"""Persist one explicit, single-use superuser claim token."""

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from apeiria.files import locked, write
from apeiria.superusers import management

if TYPE_CHECKING:
    from apeiria.platforms import PlatformIdentity
    from apeiria.superusers.service import Superusers

CLAIM_SECONDS = 600


class ClaimError(ValueError):
    """Report a claim state that cannot be safely completed."""


@dataclass(frozen=True)
class IssuedClaim:
    """Return the one-time token and its fixed expiration to its administrator."""

    token: str
    expires_at: int


@dataclass(frozen=True)
class ClaimStatus:
    """Describe persisted claim state without exposing the token."""

    state: str
    expires_at: int | None = None
    identity: str | None = None


class Claims:
    """Coordinate token lifecycle, YAML grants and the applied authority view."""

    def __init__(self, root: Path, authority: Superusers | None = None) -> None:
        """Bind claim persistence to one application directory and authority."""
        self._path = root / "data/superuser-claim.json"
        self._config = root / "data/config.yaml"
        self._authority = authority

    def status(self, *, now: int | None = None) -> ClaimStatus:
        """Read claim status without returning its token verifier."""
        record = self._load()
        if record is None:
            return ClaimStatus(state="absent")
        timestamp = int(time.time()) if now is None else now
        return self._status(record, timestamp)

    def generate(self, *, now: int | None = None) -> IssuedClaim:
        """Explicitly create or replace the sole valid ten-minute token."""
        timestamp = int(time.time()) if now is None else now
        token = secrets.token_urlsafe(32)
        record = {
            "state": "active",
            "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
            "expires_at": timestamp + CLAIM_SECONDS,
        }
        with locked(self._path):
            self._save(record)
        return IssuedClaim(token=token, expires_at=timestamp + CLAIM_SECONDS)

    def revoke(self) -> ClaimStatus:
        """Invalidate the current token without removing a committed grant."""
        with locked(self._path):
            record = self._load()
            if record is None:
                return ClaimStatus(state="absent")
            if record["state"] in {"active", "bound"}:
                record["state"] = "revoked"
                self._save(record)
            return self._status(record, int(time.time()))

    def claim(
        self,
        token: str,
        identity: PlatformIdentity,
        *,
        now: int | None = None,
    ) -> bool:
        """Bind and persist one token to one physical identity, at most once.

        A durable ``bound`` phase precedes the authority grant. Repeating the same
        claim after an interruption can finish that identity's grant; another
        identity can never take over the token.
        """
        authority = self._authority
        if authority is None:
            raise ClaimError("认领需要当前超级用户授权")
        timestamp = int(time.time()) if now is None else now
        supplied = hashlib.sha256(token.encode("utf-8")).hexdigest()
        canonical = str(identity)
        with locked(self._path):
            from apeiria import config

            record = self._load()
            if record is None or not hmac.compare_digest(
                str(record.get("token_hash", "")), supplied
            ):
                return False
            state = record["state"]
            if state == "active":
                if cast("int", record["expires_at"]) <= timestamp:
                    record["state"] = "expired"
                    self._save(record)
                    return False
                try:
                    baseline = management.read(self._config)
                except (config.ConfigError, OSError) as exc:
                    raise ClaimError("认领状态待核对") from exc
                record.update(
                    state="bound",
                    identity=canonical,
                    base_revision=baseline.revision,
                )
                self._save(record)
            elif state != "bound" or record.get("identity") != canonical:
                return False

            try:
                authority.grant_current(
                    self._config,
                    canonical,
                    expected_revision=str(record["base_revision"]),
                )
            except (config.ConfigError, OSError) as exc:
                raise ClaimError("认领结果待核对") from exc
            record["state"] = "claimed"
            self._save(record)
        return True

    def _load(self) -> dict[str, object] | None:
        """Read and structurally validate the private persisted state."""
        if not self._path.exists():
            return None
        try:
            value = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            message = "认领状态无法读取，请通过管理入口核对"
            raise ClaimError(message) from exc
        if not isinstance(value, dict) or value.get("state") not in {
            "active",
            "bound",
            "claimed",
            "expired",
            "revoked",
        }:
            raise ClaimError("认领状态无效，请通过管理入口核对")
        return value

    def _save(self, record: Mapping[str, object]) -> None:
        """Atomically retain claim verifier and recovery state in a private file."""
        payload = json.dumps(record, ensure_ascii=True, sort_keys=True).encode("utf-8")
        write(self._path, payload, replace=True)

    @staticmethod
    def _status(record: dict[str, object], now: int) -> ClaimStatus:
        """Project the private state without returning token material."""
        state = str(record["state"])
        expires_at = cast("int", record["expires_at"])
        if state == "active" and expires_at <= now:
            state = "expired"
        return ClaimStatus(
            state=state,
            expires_at=expires_at,
            identity=cast("str | None", record.get("identity")),
        )


__all__ = ["CLAIM_SECONDS", "ClaimError", "ClaimStatus", "Claims", "IssuedClaim"]
