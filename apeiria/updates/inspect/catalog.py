"""Read stable GitHub release metadata without the retired operation model."""

from pathlib import Path

from apeiria.updates.types import Catalog

from .git import Repository


async def releases(
    repository: Repository,
    folder: Path,
    remote: str = "origin",
    *,
    include_prerelease: bool = False,
) -> Catalog:
    """Read locally cached GitHub release metadata."""
    from apeiria.updates.inspect.releases import listing

    return await listing(
        repository, folder, remote, include_prerelease=include_prerelease
    )


async def check_releases(
    repository: Repository,
    folder: Path,
    remote: str = "origin",
    *,
    include_prerelease: bool = False,
) -> Catalog:
    """Refresh GitHub release metadata explicitly."""
    from apeiria.updates.inspect.releases import check

    return await check(
        repository, folder, remote, include_prerelease=include_prerelease
    )
