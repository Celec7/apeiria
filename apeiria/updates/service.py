"""Preview Git updates and prepare the one target used by the detached updater."""

import asyncio
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol
from uuid import uuid4

import httpx

from apeiria import journal
from apeiria.frontend import Frontend, FrontendError
from apeiria.process import run
from apeiria.updates.execution import candidate as candidate_views
from apeiria.updates.execution.candidate import inputs_stale
from apeiria.updates.inspect.catalog import check_releases, releases
from apeiria.updates.inspect.checks import dirty, protected
from apeiria.updates.inspect.git import Repository
from apeiria.updates.records import history, tokens
from apeiria.updates.records.model import Channel, UpdateRecord
from apeiria.updates.types import (
    Bundle,
    Catalog,
    Preview,
    Reference,
    Release,
    Snapshot,
    UpdateError,
)

MAX_ASSET_BYTES = 50 * 1024 * 1024
DOWNLOAD_TIMEOUT = 60
BUILD_TIMEOUT = 600
TRUSTED_SOURCE = "https://github.com"


class _Restart(Protocol):
    """Expose the one process action needed by an accepted update."""

    def shutdown(self) -> None:
        """Request native shutdown without replacing the old process."""


def _spawn_updater(
    root: Path, identity: str, pid: int, log: Path
) -> subprocess.Popen[bytes]:
    """Start the detached updater outside the event loop thread."""
    with log.open("ab") as stream:
        return subprocess.Popen(
            [
                sys.executable,
                "-m",
                "apeiria.updates.execution.updater",
                "--root",
                str(root),
                "--id",
                identity,
                "--pid",
                str(pid),
            ],
            cwd=root,
            env=os.environ.copy(),
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def _blocking(preview: Preview) -> None:
    """Reject target changes that can overwrite runtime resources or local work."""
    if preview.protected_paths:
        raise UpdateError("目标涉及受保护的运行目录，禁止更新")
    if preview.submodules:
        raise UpdateError("目标包含子模块，当前更新不支持子模块")
    if preview.untracked_conflicts:
        raise UpdateError("目标会覆盖未跟踪的本地文件，请先处理")
    if any(
        "U" in change.status or change.status in {"AA", "DD"}
        for change in preview.source.changes
    ):
        raise UpdateError("工作区存在未解决的 Git 冲突")  # noqa: TRY003


def _release_for(catalog: Catalog, target: str) -> Release:
    """Resolve an exact release target without treating a commit as stable."""
    for release in catalog.releases:
        if target in {release.tag, release.version, "v" + release.version}:
            return release
    raise UpdateError("stable 通道必须选择 GitHub Release 的 tag")  # noqa: TRY003


class Engine:
    """Own Git inspection and preview preparation for one application root."""

    def __init__(
        self, root: Path, *, database: Path, mirrors: tuple[str, ...] = ()
    ) -> None:
        """Bind the checkout, protected database and optional asset mirrors."""
        self.root = root.resolve()
        self.database = database.resolve()
        self.mirrors = tuple(value.rstrip("/") for value in mirrors)
        self.repository = Repository(self.root)

    @property
    def busy(self) -> bool:
        """Report an update that has been handed to the detached updater."""
        return history.current(self.root) is not None

    @property
    def supported(self) -> bool:
        """Report whether this directory is a Git checkout update can own."""
        return (self.root / ".git").exists()

    def get(self, identity: str) -> UpdateRecord:
        """Read one retained update record and its bounded log."""
        return history.read(self.root, identity)

    def logs(self, identity: str, *, after: int = 0) -> tuple[journal.Entry, ...]:
        """Read one bounded page of retained update progress."""
        return history.entries(self.root, identity, after=after)

    async def status(self) -> Snapshot:
        """Read the current checkout without changing it."""
        return await self.repository.status()

    async def refs(self) -> tuple[Reference, ...]:
        """Read local branches, remotes and tags."""
        return await self.repository.refs()

    async def releases(
        self, remote: str = "origin", *, include_prerelease: bool = False
    ) -> Catalog:
        """Read cached GitHub release metadata for the stable channel."""
        return await releases(
            self.repository,
            self.root / history.ROOT,
            remote,
            include_prerelease=include_prerelease,
        )

    async def check_releases(
        self, remote: str = "origin", *, include_prerelease: bool = False
    ) -> Catalog:
        """Refresh the stable channel's release metadata explicitly."""
        return await check_releases(
            self.repository,
            self.root / history.ROOT,
            remote,
            include_prerelease=include_prerelease,
        )

    async def preview(self, target: str, channel: Channel) -> tuple[UpdateRecord, str]:
        """Prepare a candidate and retain one dormant update record."""
        preview = await self.repository.preview(target)
        _blocking(preview)
        protected_paths = protected(self.root, (self.database,))
        if dirty(preview.source, protected_paths):
            raise UpdateError("工作区存在本地源码改动；请先提交、stash 或手动处理")  # noqa: TRY003

        identity = uuid4().hex
        update_dir = history.directory(self.root, identity)
        update_dir.mkdir(parents=True, exist_ok=True)
        frontend_dir = update_dir / "frontend"
        frontend: Bundle | None = None
        frontend_kind = "build" if channel == "dev" else "release"

        if channel == "stable":
            catalog = await self.releases()
            release = _release_for(catalog, target)
            frontend = release.frontend
            if frontend is None:
                raise UpdateError("该 Release 没有配套的 apeiria-webui.zip")  # noqa: TRY003
            if frontend.source_revision != preview.target.id:
                raise UpdateError("前端资产的源码提交与目标 commit 不一致")  # noqa: TRY003
            await self._download_frontend(frontend, update_dir / "asset.zip")
            await self._verify_frontend(
                update_dir / "asset.zip", frontend, frontend_dir
            )

        async def prepare_frontend(worktree: Path) -> None:
            """Install the pinned release or build the target's frontend."""
            dist = worktree / "webui" / "dist"
            if channel == "stable":
                if dist.exists():
                    shutil.rmtree(dist)
                shutil.copytree(frontend_dir, dist)
                return
            await self._build_frontend(worktree)
            if not dist.is_dir():
                raise UpdateError("前端构建没有生成 webui/dist")  # noqa: TRY003
            if frontend_dir.exists():
                shutil.rmtree(frontend_dir)
            shutil.copytree(dist, frontend_dir)

        token, token_hash, expires_at = tokens.mint()
        with journal.record(update_dir):
            candidate = await candidate_views.prepare(
                SimpleNamespace(repository=self.repository),
                target,
                frontend=prepare_frontend,
            )

        now = time.time()
        record = UpdateRecord(
            id=identity,
            channel=channel,
            target_ref=target,
            preview=preview,
            candidate=candidate,
            frontend_kind=frontend_kind,
            frontend=frontend,
            frontend_dist=frontend_dir,
            token_hash=token_hash,
            token_expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        return history.save(self.root, record), token

    async def apply(self, identity: str, restart: _Restart | None) -> UpdateRecord:
        """Start the detached updater and request a clean native shutdown."""
        record = history.read(self.root, identity)
        if record.phase != "prepared":
            raise UpdateError("更新记录不处于可执行状态")
        current = await self.repository.status()
        if current.revision != record.preview.source.revision:
            raise UpdateError("工作区已变化，请重新预览")
        if inputs_stale(self.root, record.candidate):
            raise UpdateError("配置或扩展环境已变化，请重新预览")
        log = history.directory(self.root, identity) / "updater.log"
        process = await asyncio.to_thread(
            _spawn_updater, self.root, identity, os.getpid(), log
        )
        history.set_current(self.root, identity)
        try:
            if restart is not None:
                restart.shutdown()
        except Exception:
            process.terminate()
            history.clear_current(self.root)
            raise
        return record

    async def _download_frontend(self, bundle: Bundle, destination: Path) -> None:
        """Download a bounded release asset through configured mirrors or GitHub."""
        if not bundle.url.startswith(TRUSTED_SOURCE + "/"):
            raise UpdateError("stable 前端资产必须来自 GitHub")  # noqa: TRY003
        urls = [*(f"{mirror}/{bundle.url}" for mirror in self.mirrors), bundle.url]
        for url in urls:
            try:
                content = await self._fetch(url)
            except httpx.HTTPError, TimeoutError, OSError:
                continue
            if hashlib.sha256(content).hexdigest() != bundle.sha256:
                continue
            destination.write_bytes(content)
            return
        raise UpdateError("stable 前端资产下载失败或摘要不匹配")  # noqa: TRY003

    async def _fetch(self, url: str) -> bytes:
        """Read one asset attempt without trusting a declared content length."""
        content = bytearray()
        async with asyncio.timeout(DOWNLOAD_TIMEOUT):
            async with (
                httpx.AsyncClient(
                    timeout=httpx.Timeout(20), follow_redirects=True
                ) as client,
                client.stream("GET", url) as response,
            ):
                response.raise_for_status()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_ASSET_BYTES:
                        raise UpdateError("前端发布包超过 50 MiB")  # noqa: TRY003
        return bytes(content)

    async def _verify_frontend(
        self, archive: Path, bundle: Bundle, destination: Path
    ) -> None:
        """Validate the archive through the existing immutable-frontend boundary."""
        try:
            release = await asyncio.to_thread(
                Frontend(self.root).prepare,
                archive,
                sha256=bundle.sha256,
                backend_version=bundle.backend_version,
                source_revision=bundle.source_revision,
            )
        except (FrontendError, OSError) as exc:
            raise UpdateError(str(exc)) from exc
        source = self.root / "data" / "webui" / "releases" / release.id
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(source, destination)

    async def _build_frontend(self, worktree: Path) -> None:
        """Build the target frontend with the explicitly required Node toolchain."""
        pnpm = shutil.which("pnpm")
        if pnpm is None:
            raise UpdateError("dev 通道需要 pnpm 和 Node 来构建 webui")  # noqa: TRY003
        webui = worktree / "webui"
        install = await run(
            [pnpm, "install", "--frozen-lockfile"],
            cwd=webui,
            timeout=BUILD_TIMEOUT,
        )
        if install.returncode:
            raise UpdateError("前端依赖安装失败")
        build = await run([pnpm, "build"], cwd=webui, timeout=BUILD_TIMEOUT)
        if build.returncode:
            raise UpdateError("前端构建失败")
