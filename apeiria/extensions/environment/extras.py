"""Read and rewrite optional feature groups without exposing dependency graphs."""

from collections.abc import Iterable

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

__all__ = ["feature_extras", "with_extras"]

_DEVELOPMENT_EXTRAS = {
    "ci",
    "coverage",
    "dev",
    "develop",
    "development",
    "docs",
    "doc",
    "lint",
    "mypy",
    "ruff",
    "test",
    "testing",
    "tests",
    "typing",
}


def feature_extras(names: Iterable[str]) -> tuple[str, ...]:
    """Normalize extras and hide conventional development-only groups."""
    normalized = {
        canonicalize_name(name)
        for name in names
        if isinstance(name, str) and name.strip()
    }
    return tuple(sorted(normalized - _DEVELOPMENT_EXTRAS))


def with_extras(requirement: str, extras: Iterable[str]) -> str:
    """Merge selected feature extras into one index requirement."""
    selected = {canonicalize_name(item) for item in extras if item.strip()}
    if not selected:
        return requirement
    try:
        parsed = Requirement(requirement)
    except InvalidRequirement as exc:
        message = "发行包 requirement 无效"
        raise ValueError(message) from exc
    text = parsed.name
    all_extras = set(parsed.extras) | selected
    if all_extras:
        text += f"[{','.join(sorted(all_extras))}]"
    text += str(parsed.specifier)
    if parsed.marker:
        text += f"; {parsed.marker}"
    return text
