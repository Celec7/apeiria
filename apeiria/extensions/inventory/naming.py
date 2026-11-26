"""Share distribution and native module naming without owner imports."""

from packaging.utils import canonicalize_name

from apeiria.extension_entries import MODULE_PATTERN

__all__ = ["MODULE_PATTERN", "canonical_name"]


def canonical_name(value: str) -> str:
    """Normalize a distribution name using the package index convention."""
    return canonicalize_name(value)
