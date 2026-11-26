"""Validate index requirements and GitHub source strings."""

import re

from packaging.utils import canonicalize_name

from apeiria.extensions.types import ExtensionError

MAX_REQUIREMENT_LENGTH = 2048


def package_name(requirement: str) -> str:
    """Extract a registry name while leaving requirement syntax validation to uv."""
    match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[|[<>=!~;\s]|$)", requirement)
    if (
        match is None
        or not requirement.isprintable()
        or len(requirement) > MAX_REQUIREMENT_LENGTH
        or any(character in requirement for character in "@:/\\")
        or requirement.endswith((".whl", ".zip", ".tar.gz"))
    ):
        reason = (
            "请提供发行包 requirement，例如 example-plugin>=1；URL 使用 GitHub 来源"
        )
        raise ExtensionError(reason)
    return canonicalize_name(match[1])


def github_url(target: str) -> str:
    """Normalize one GitHub repository and optional revision into a uv target."""
    value = target.removeprefix("git+").removeprefix("https://github.com/")
    repository, separator, revision = value.partition("@")
    repository = repository.removesuffix(".git")
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repository)
        or repository.split("/")[-1] in {".", ".."}
        or (
            separator
            and (not revision or not re.fullmatch(r"[A-Za-z0-9_./-]+", revision))
        )
    ):
        reason = "请提供 GitHub owner/repository[@revision] 或对应 HTTPS 仓库地址"
        raise ExtensionError(reason)
    return f"git+https://github.com/{repository}.git" + (
        f"@{revision}" if separator else ""
    )
