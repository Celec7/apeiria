"""Read installed distribution metadata and shared versions from Python environments."""

import sysconfig
import tomllib
from importlib.metadata import Distribution, distributions
from pathlib import Path

from packaging.utils import canonicalize_name

__all__ = ["find_distribution", "project_name", "shared_versions"]


def find_distribution(site_packages: Path, name: str) -> Distribution | None:
    """Find one installed distribution by normalized project name.

    Args:
        site_packages: Site-packages directory of the environment to inspect.
        name: Distribution name in any accepted separator convention.
    """
    expected = canonicalize_name(name)
    return next(
        (
            item
            for item in distributions(path=[str(site_packages)])
            if canonicalize_name(item.metadata.get("Name", "")) == expected
        ),
        None,
    )


def project_name(project: Path) -> str | None:
    """Read a local project's distribution name from its PEP 621 metadata."""
    try:
        value = tomllib.loads((project / "pyproject.toml").read_text())
        name = value.get("project", {}).get("name")
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return None
    return name if isinstance(name, str) else None


def shared_versions(*, environment: Path | None = None) -> dict[str, str]:
    """Read normalized shared package versions from one Python environment.

    Args:
        environment: Virtual environment root, or the current interpreter if absent.
    """
    paths = sorted({sysconfig.get_path("purelib"), sysconfig.get_path("platlib")})
    if environment is not None:
        paths = sorted(
            {
                sysconfig.get_path(
                    name, vars={"base": str(environment), "platbase": str(environment)}
                )
                for name in ("purelib", "platlib")
            }
        )
    return {
        canonicalize_name(distribution.metadata["Name"]): distribution.version
        for distribution in distributions(path=paths)
        if distribution.metadata["Name"]
        and canonicalize_name(distribution.metadata["Name"]) != "apeiria-bot"
    }
