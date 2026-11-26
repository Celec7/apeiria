"""Own the current application-wide superuser authority snapshot."""

from apeiria.superusers.claims import ClaimError
from apeiria.superusers.management import GrantSnapshot

__all__ = [
    "ClaimError",
    "GrantSnapshot",
]
