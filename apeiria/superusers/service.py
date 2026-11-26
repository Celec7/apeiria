"""Implement the replaceable superuser authority snapshot."""

from collections.abc import Collection, Iterable
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Literal

from apeiria.platforms import PlatformIdentity

if TYPE_CHECKING:
    from apeiria.superusers.management import GrantSnapshot

__all__ = ["Superusers"]


class Superusers:
    """Answer superuser checks from one replaceable immutable identity snapshot.

    Args:
        identities: Canonical platform-qualified physical identities.
    """

    def __init__(self, identities: Collection[str] = ()) -> None:
        """Build the initial authority snapshot from canonical identities."""
        self._identities = self._parse(identities)
        self._change_lock = RLock()

    @staticmethod
    def _parse(identities: Iterable[str]) -> frozenset[PlatformIdentity]:
        """Parse the configured identities without accepting bare-ID grants."""
        return frozenset(PlatformIdentity.parse(value) for value in identities)

    def allows(self, identity: PlatformIdentity) -> bool:
        """Return whether the exact physical platform identity is authorized."""
        return identity in self._identities

    def subjects(self, platform: str) -> tuple[str, ...]:
        """Return authorized physical IDs for one exact platform namespace."""
        return tuple(
            sorted(
                identity.subject
                for identity in self._identities
                if identity.platform == platform
            )
        )

    def identities(self) -> tuple[PlatformIdentity, ...]:
        """Return the current canonical principals in stable order."""
        return tuple(sorted(self._identities, key=str))

    def replace(self, identities: Collection[str]) -> None:
        """Atomically replace the in-memory view after its source is committed."""
        parsed = self._parse(identities)
        with self._change_lock:
            self._identities = parsed

    def apply_change(
        self,
        path: Path,
        identity: str,
        operation: Literal["grant", "revoke"],
        *,
        expected_revision: str,
    ) -> GrantSnapshot:
        """Persist a focused grant change and swap the shared runtime snapshot."""
        from apeiria.superusers import management

        with self._change_lock:
            saved = management.change(
                path,
                identity,
                operation,
                expected_revision=expected_revision,
            )
            self._identities = self._parse(saved.identities)
            return saved

    def grant_current(
        self, path: Path, identity: str, *, expected_revision: str
    ) -> GrantSnapshot:
        """Idempotently apply a claim grant without crossing a changed source."""
        from apeiria.superusers import management

        with self._change_lock:
            saved = management.read(path)
            if identity in saved.identities:
                self._identities = self._parse(saved.identities)
                return saved
            if saved.revision != expected_revision:
                from apeiria.config import ConfigConflictError

                message = "认领期间配置版本已变化，需由管理入口核对"
                raise ConfigConflictError(message)
            if identity not in saved.identities:
                saved = management.change(
                    path,
                    identity,
                    "grant",
                    expected_revision=expected_revision,
                )
            self._identities = self._parse(saved.identities)
            return saved
