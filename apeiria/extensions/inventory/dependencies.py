"""Describe installed distribution dependency relationships without importing code."""

from collections.abc import Iterable
from importlib.metadata import Distribution, distributions

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

__all__ = [
    "application_distributions",
    "dependency_owners",
    "distribution_for",
]


def application_distributions() -> dict[str, Distribution]:
    """Read the current application environment keyed by canonical package name."""
    return {
        canonicalize_name(name): distribution
        for distribution in distributions()
        if (name := distribution.metadata.get("Name"))
    }


def distribution_for(name: str) -> Distribution | None:
    """Find one distribution in the current application environment."""
    return application_distributions().get(canonicalize_name(name))


def dependency_owners(
    installed: Iterable[Distribution],
) -> dict[str, tuple[str, ...]]:
    """Map each hard dependency to the distributions that require it.

    Optional extras are deliberately excluded: an extra that is not selected is
    not evidence that the package is part of the installed extension graph.
    """
    owners: dict[str, set[str]] = {}
    for distribution in installed:
        raw = distribution.metadata.get("Name")
        if not raw:
            continue
        owner = canonicalize_name(raw)
        for value in distribution.metadata.get_all("Requires-Dist") or ():
            try:
                requirement = Requirement(value)
            except InvalidRequirement:
                continue
            marker = str(requirement.marker or "")
            if "extra" in marker:
                continue
            name = canonicalize_name(requirement.name)
            if name != owner:
                owners.setdefault(name, set()).add(owner)
    return {name: tuple(sorted(values)) for name, values in owners.items()}
