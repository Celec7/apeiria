"""Discover SemVer Git tags and cached release notes for application updates."""

import asyncio
import hashlib
import json
import re
import time
import tomllib
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from apeiria.files import write
from apeiria.updates.inspect.git import Repository
from apeiria.updates.types import (
    Asset,
    Bundle,
    Catalog,
    Commit,
    Release,
    UpdateError,
)

MAX_TAGS = 500
MAX_RELEASE_BYTES = 2 * 1024 * 1024
STALE_AFTER_SECONDS = 24 * 60 * 60
REPOSITORY_PARTS = 2
HTTP_ERROR_STATUS = 400
HTTP_NOT_MODIFIED = 304
SemVer = tuple[int, int, int, tuple[str, ...], str]
Tag = tuple[SemVer, str, str, str]
SEMVER = re.compile(
    r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
GITHUB_SSH = re.compile(r"^(?:git@|ssh://git@)github\.com[:/]([^/]+)/([^/]+)$")


class _Cache(BaseModel):
    """Keep the sanitized GitHub release list, notes, assets and fetch time."""

    model_config = ConfigDict(extra="forbid")
    remote: str
    fetched_at: float | None = None
    releases: tuple[str, ...] = ()
    etag: str | None = None
    notes: dict[str, str] = Field(default_factory=dict)
    assets: dict[str, Asset] = Field(default_factory=dict)
    repository: tuple[str, str] | None = None


def semver(tag: str) -> SemVer | None:
    """Parse strict v-prefixed SemVer without treating PEP 440 as SemVer."""
    match = SEMVER.fullmatch(tag)
    if match is None:
        return None
    major, minor, patch, prerelease, build = match.groups()
    identifiers = tuple(prerelease.split(".")) if prerelease else ()
    if any(
        identifier.isdigit() and len(identifier) > 1 and identifier.startswith("0")
        for identifier in identifiers
    ):
        return None
    return int(major), int(minor), int(patch), identifiers, build or ""


def _order(version: SemVer) -> tuple[object, ...]:
    """Order SemVer identifiers with numeric prereleases below text identifiers."""
    major, minor, patch, prerelease, _build = version
    pre_key = tuple(
        (0, int(item)) if item.isdigit() else (1, item) for item in prerelease
    )
    return major, minor, patch, (1, ()) if not prerelease else (0, pre_key)


def github_repository(url: str) -> tuple[str, str] | None:
    """Extract an owner and repository only from a public github.com origin."""
    ssh = GITHUB_SSH.fullmatch(url.removesuffix(".git"))
    if ssh:
        return ssh.group(1), ssh.group(2)
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.hostname != "github.com":
        return None
    parts = parsed.path.strip("/").removesuffix(".git").split("/")
    if len(parts) != REPOSITORY_PARTS or not all(parts):
        return None
    return parts[0], parts[1]


async def _remote_identity(
    repository: Repository, remote: str
) -> tuple[str, str] | None:
    """Resolve the selected remote to a GitHub repository identity."""
    try:
        url = (await repository._git("remote", "get-url", remote)).strip()
    except UpdateError:
        return None
    return github_repository(url)


def _cache_path(directory: Path, remote: str) -> Path:
    """Derive a private cache path without embedding an arbitrary remote name."""
    digest = hashlib.sha256(remote.encode()).hexdigest()[:16]
    return directory / f"releases-{digest}.json"


def _read_cache(directory: Path, remote: str) -> _Cache:
    """Load one validated cache or use an empty offline cache after corruption."""
    try:
        cache = _Cache.model_validate_json(_cache_path(directory, remote).read_bytes())
    except FileNotFoundError:
        return _Cache(remote=remote)
    except OSError, ValidationError:
        logger.warning("Application release-note cache is unreadable")
        return _Cache(remote=remote)
    return cache if cache.remote == remote else _Cache(remote=remote)


async def _github_payload(
    endpoint: str, etag: str | None = None
) -> tuple[object | None, str | None, bool]:
    """Read a bounded GitHub response and report its ETag validation state."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Apeiria-Application-Updater",
    }
    if etag:
        headers["If-None-Match"] = etag
    try:
        async with (
            asyncio.timeout(8),
            httpx.AsyncClient(
                timeout=httpx.Timeout(6), follow_redirects=False
            ) as client,
            client.stream(
                "GET",
                endpoint,
                headers=headers,
            ) as response,
        ):
            if response.status_code == HTTP_NOT_MODIFIED:
                return None, etag, True
            if response.status_code >= HTTP_ERROR_STATUS:
                return None, None, False
            content = bytearray()
            async for block in response.aiter_bytes():
                content.extend(block)
                if len(content) > MAX_RELEASE_BYTES:
                    return None, None, False
            return json.loads(content), response.headers.get("etag"), False
    except httpx.HTTPError, TimeoutError, ValueError:
        return None, None, False


def _notes(payload: object) -> dict[str, str] | None:
    """Extract bounded release Markdown from a validated GitHub response."""
    if not isinstance(payload, list):
        return None
    result: dict[str, str] = {}
    for item in payload:
        if not isinstance(item, Mapping) or item.get("draft") is True:
            continue
        tag = item.get("tag_name")
        body = item.get("body")
        if isinstance(tag, str) and isinstance(body, str):
            result[tag] = body[:100_000]
    return result


def _release_tags(payload: object) -> tuple[str, ...] | None:
    """Read strict SemVer release tags from a GitHub response without notes."""
    if not isinstance(payload, list):
        return None
    result = []
    for item in payload:
        if not isinstance(item, Mapping) or item.get("draft") is True:
            continue
        tag = item.get("tag_name")
        if isinstance(tag, str) and semver(tag) is not None:
            result.append(tag)
    return tuple(result)


async def _github_identity_payload(
    identity: tuple[str, str], etag: str | None = None
) -> tuple[object | None, str | None, bool]:
    """Read bounded release metadata for one validated GitHub repository identity."""
    owner, name = (quote(part, safe="") for part in identity)
    endpoint = f"https://api.github.com/repos/{owner}/{name}/releases?per_page=100"
    return await _github_payload(endpoint, etag)


async def _github_releases(
    repository: Repository, remote: str, etag: str | None = None
) -> tuple[object | None, str | None, bool]:
    """Read release metadata only when the selected remote points to github.com."""
    identity = await _remote_identity(repository, remote)
    if identity is None:
        return None, None, False
    return await _github_identity_payload(identity, etag)


def _asset_map(
    payload: object, identity: tuple[str, str], filename: str
) -> dict[str, Asset]:
    """Accept one uploaded archive with an exact repository URL and SHA-256."""
    if not isinstance(payload, list):
        return {}
    owner, name = (quote(part, safe="") for part in identity)
    result = {}
    for item in payload:
        if not isinstance(item, dict) or item.get("draft") is True:
            continue
        tag = item.get("tag_name")
        assets = item.get("assets")
        if not isinstance(tag, str) or not isinstance(assets, list):
            continue
        expected = (
            f"https://github.com/{owner}/{name}/releases/download/"
            f"{quote(tag, safe='')}/{filename}"
        )
        candidates = [
            asset
            for asset in assets
            if isinstance(asset, dict) and asset.get("name") == filename
        ]
        if len(candidates) != 1:
            continue
        asset = candidates[0]
        digest = asset.get("digest")
        if (
            asset.get("state") != "uploaded"
            or asset.get("browser_download_url") != expected
            or not isinstance(digest, str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
        ):
            continue
        result[tag] = Asset(url=expected, sha256=digest.removeprefix("sha256:"))
    return result


def _assets(payload: object, identity: tuple[str, str]) -> dict[str, Asset]:
    """Collect the paired WebUI archive from one release payload."""
    return _asset_map(payload, identity, "apeiria-webui.zip")


async def _bundle(repository: Repository, asset: Asset, commit: str) -> Bundle | None:
    """Read target compatibility from its pinned project rather than a tag label."""
    try:
        project = tomllib.loads(
            await repository._git("show", f"{commit}:pyproject.toml")
        )
        metadata = project.get("project")
        if not isinstance(metadata, dict):
            return None
        target = metadata.get("version")
        if not isinstance(target, str):
            return None
        return Bundle(
            **asset.model_dump(), source_revision=commit, backend_version=target
        )
    except UpdateError, tomllib.TOMLDecodeError, ValidationError:
        return None


async def _tags(repository: Repository) -> list[Tag]:
    """Read annotated and lightweight SemVer tags with one Git process."""
    raw = await repository._git(
        "for-each-ref",
        "--format=%(refname)%00%(objectname)%00%(*objectname)%00%(contents:subject)",
        "refs/tags",
    )
    result = []
    for line in raw.removesuffix("\n").split("\n"):
        if not line:
            continue
        ref, object_id, peeled, annotation = line.split("\0", 3)
        parsed = semver(ref.removeprefix("refs/tags/"))
        if parsed is not None:
            result.append((parsed, ref, peeled or object_id, annotation))
    result.sort(key=lambda item: _order(item[0]), reverse=True)
    return result[:MAX_TAGS]


async def _commits(
    repository: Repository,
    tags: list[Tag],
) -> dict[str, Commit]:
    """Read commit identities and summaries for all candidates in one Git call."""
    if not tags:
        return {}
    raw = await repository._git(
        "log",
        "--no-walk",
        "--format=%H%x00%ct%x00%s",
        *(commit_id for _, _, commit_id, _ in tags),
    )
    result = {}
    for line in raw.removesuffix("\n").split("\n"):
        if line:
            identity, timestamp, subject = line.split("\0", 2)
            result[identity] = Commit(
                id=identity, timestamp=int(timestamp), subject=subject
            )
    return result


async def _catalog(
    repository: Repository,
    cache: _Cache,
    refresh_error: str | None,
    *,
    include_prerelease: bool,
    release_tags: tuple[str, ...],
    refresh_failed: bool = False,
) -> Catalog:
    """Pair the GitHub release list with exact local tag commits and notes."""
    tags = await _tags(repository)
    by_version = {
        ref.removeprefix("refs/tags/"): (parsed, ref, commit_id, annotation)
        for parsed, ref, commit_id, annotation in tags
    }
    selected = [
        by_version[version] for version in release_tags if version in by_version
    ]
    selected.sort(key=lambda item: _order(item[0]), reverse=True)
    missing = tuple(version for version in release_tags if version not in by_version)
    if missing and refresh_error is None:
        refresh_error = "部分 Release Tag 未在本地解析；请重新检查更新"
    try:
        origin = github_repository(
            (await repository._git("remote", "get-url", cache.remote)).strip()
        )
    except UpdateError:
        origin = None
    commits = await _commits(repository, selected)
    current_head = (await repository._git("rev-parse", "HEAD^{commit}")).strip()
    current_tag = next(
        (
            version
            for version in release_tags
            if version in by_version and by_version[version][2] == current_head
        ),
        None,
    )
    current_value = current_tag
    if current_value is None:
        current_value = (
            "开发构建 "
            + (await repository._git("rev-parse", "--short=7", "HEAD")).strip()
        )
    releases = []
    for parsed, ref, commit_id, annotation in selected:
        version = ref.removeprefix("refs/tags/")
        commit = commits.get(commit_id)
        if commit is None or (parsed[3] and not include_prerelease):
            continue
        cached_notes = cache.notes.get(version)
        notes = cached_notes or annotation or commit.subject
        source = (
            "github-release"
            if cached_notes
            else "tag-annotation"
            if annotation
            else "commit-summary"
        )
        releases.append(
            Release(
                tag=ref,
                version=version,
                prerelease=bool(parsed[3]),
                commit=commit,
                notes=notes,
                notes_source=source,
                frontend=(
                    await _bundle(repository, cache.assets[version], commit_id)
                    if version in cache.assets and origin == cache.repository
                    else None
                ),
            )
        )
    stable = next((item for item in releases if not item.prerelease), None)
    return Catalog(
        remote=cache.remote,
        current=current_value,
        recommended=stable.tag if stable else None,
        fetched_at=cache.fetched_at,
        stale=(
            cache.fetched_at is None
            or time.time() - cache.fetched_at > STALE_AFTER_SECONDS
            or refresh_failed
        ),
        include_prerelease=include_prerelease,
        refresh_error=refresh_error,
        releases=tuple(releases),
    )


async def check(
    repository: Repository,
    directory: Path,
    remote: str = "origin",
    *,
    include_prerelease: bool = False,
) -> Catalog:
    """Refresh one GitHub remote and expose its cached Release catalog."""
    cache = _read_cache(directory, remote)
    refresh_error = None
    refresh_failed = False
    identity = await _remote_identity(repository, remote)
    if identity is None:
        return await _catalog(
            repository,
            cache,
            "更新来源必须指向 GitHub 仓库",
            include_prerelease=include_prerelease,
            release_tags=(),
            refresh_failed=True,
        )
    if cache.repository is not None and cache.repository != identity:
        cache = _Cache(remote=remote)
    try:
        await repository.refresh(remote)
    except UpdateError:
        refresh_failed = True
        refresh_error = "远端刷新失败，当前显示上次缓存；请检查网络后重试"
        release_tags = cache.releases
    else:
        payload, response_etag, not_modified = await _github_releases(
            repository, remote, cache.etag
        )
        if not_modified:
            cache = cache.model_copy(
                update={
                    "fetched_at": time.time(),
                    "repository": identity,
                }
            )
            release_tags = cache.releases
            write(
                _cache_path(directory, remote),
                cache.model_dump_json().encode(),
                replace=True,
            )
        else:
            release_tags = _release_tags(payload)
            if release_tags is None:
                refresh_failed = True
                refresh_error = "GitHub Releases 暂不可用；当前显示上次缓存"
                release_tags = cache.releases
            else:
                cache = cache.model_copy(
                    update={
                        "fetched_at": time.time(),
                        "releases": release_tags,
                        "repository": identity,
                        "etag": response_etag,
                    }
                )
                notes = _notes(payload)
                if notes is not None:
                    cache = cache.model_copy(update={"notes": {**cache.notes, **notes}})
                if payload is not None:
                    cache = cache.model_copy(
                        update={"assets": _assets(payload, identity)}
                    )
                write(
                    _cache_path(directory, remote),
                    cache.model_dump_json().encode(),
                    replace=True,
                )
    return await _catalog(
        repository,
        cache,
        refresh_error,
        include_prerelease=include_prerelease,
        release_tags=release_tags,
        refresh_failed=refresh_failed,
    )


async def listing(
    repository: Repository,
    directory: Path,
    remote: str = "origin",
    *,
    include_prerelease: bool = False,
) -> Catalog:
    """Read the cached GitHub Release catalog without network access."""
    cache = _read_cache(directory, remote)
    identity = await _remote_identity(repository, remote)
    if cache.repository is not None and cache.repository != identity:
        cache = _Cache(remote=remote)
    return await _catalog(
        repository,
        cache,
        None,
        include_prerelease=include_prerelease,
        release_tags=cache.releases,
    )
