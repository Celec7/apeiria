"""Own immutable attachment content, named references and automatic collection."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import stat
import tempfile
import time
from collections.abc import AsyncIterable, Callable, Sequence
from pathlib import Path
from typing import BinaryIO, Literal

import httpx
from nonebot.log import logger
from sqlalchemy import delete, func, or_, select, update

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    AttachmentBlobRow,
    AttachmentCollectorRow,
    AttachmentOwnerRow,
    AttachmentRow,
    MessageAttachmentRow,
)
from apeiria.failure import report_failure
from apeiria.lifecycle import settle
from apeiria.messaging.types import (
    MAX_ATTACHMENT_SIZE,
    MAX_CURSOR,
    MAX_PAGE_SIZE,
    AttachmentError,
    AttachmentUnavailableError,
)

from . import download, files
from .content import AttachmentContent, AttachmentContentContext
from .ports import AttachmentReferences, MessageMedia
from .types import (
    Attachment,
    AttachmentPage,
    AttachmentStorage,
    CollectionReport,
    FileUsage,
    MediaSource,
)

__all__ = [
    "ACCESS_TOUCH_MS",
    "CACHE_TTL_MS",
    "MAX_ATTACHMENT_SIZE",
    "RETIRE_GRACE_MS",
    "SWEEP_BATCH",
    "SWEEP_INTERVAL_MS",
    "UPLOAD_LEASE_MS",
    "UPLOAD_TTL_MS",
    "Attachment",
    "AttachmentContent",
    "AttachmentContentContext",
    "AttachmentPage",
    "AttachmentStorage",
    "Attachments",
    "CollectionReport",
]

DAY_MS = 24 * 60 * 60 * 1000
MAX_NAME_LENGTH = 255
UPLOAD_LEASE_MS = 30 * DAY_MS
UPLOAD_TTL_MS = 90 * DAY_MS
CACHE_TTL_MS = 30 * DAY_MS
RETIRE_GRACE_MS = 60 * 60 * 1000
ACCESS_TOUCH_MS = 60 * 60 * 1000
SWEEP_INTERVAL_MS = 10 * 60 * 1000
SWEEP_BATCH = 200
MAX_SWEEP_BATCH = 1000
MAX_DOWNLOADS = 8
DOWNLOAD_TIMEOUT = 30
RECONCILE_BATCH = 200

_IDENTITY = re.compile(r"[0-9a-f]{32}")


def _now(clock: Callable[[], int]) -> int:
    """Read one millisecond clock value."""
    return clock()


def _deadline(now: int, ttl: int | None) -> int:
    """Return a bounded expiry, or the local never sentinel when TTL is disabled."""
    return MAX_CURSOR if ttl is None else now + ttl


def _rowcount(result: object) -> int:
    """Read a driver row count without depending on a concrete result type."""
    value = getattr(result, "rowcount", 0)
    return value if isinstance(value, int) else 0


def _identity(value: str) -> str:
    """Reject malformed attachment identities before any lookup."""
    if _IDENTITY.fullmatch(value) is None:
        reason = "附件标识无效"
        raise AttachmentError(reason)
    return value


def _name(value: str) -> str:
    """Normalize one display name and reject unsafe components."""
    name = value.replace("\\", "/").rsplit("/", 1)[-1]
    if not name or len(name) > MAX_NAME_LENGTH or not name.isprintable():
        reason = "附件名称无效"
        raise AttachmentError(reason)
    return name


def _value(ref: AttachmentRow, blob: AttachmentBlobRow) -> Attachment:
    """Project one ref and blob into an immutable public value."""
    return Attachment.model_validate(
        {
            "id": ref.id,
            "name": ref.name,
            "size": blob.size,
            "sha256": blob.sha256,
            "media_type": blob.media_type,
            "source": ref.source,
            "created_at_ms": ref.created_at_ms,
        }
    )


class Attachments:
    """Own content blobs, named references, leases and the collector."""

    def __init__(
        self,
        gate: DbWriteGate,
        directory: Path,
        *,
        references: AttachmentReferences,
        media: MessageMedia,
        upload_ttl_days: int = 90,
        cache_ttl_days: int = 30,
        clock: Callable[[], int] | None = None,
    ) -> None:
        """Bind the write gate, storage directory and read-only collaborator ports."""
        self._gate = gate
        self._directory = directory
        self._references = references
        self._media = media
        self._upload_ttl_ms = None if upload_ttl_days == 0 else upload_ttl_days * DAY_MS
        self._cache_ttl_ms = None if cache_ttl_days == 0 else cache_ttl_days * DAY_MS
        self._clock = clock or (lambda: time.time_ns() // 1_000_000)
        self._task: asyncio.Task[None] | None = None
        self._downloads: dict[tuple[int, str], asyncio.Task[Attachment]] = {}
        self._closed = False
        self._closing: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Own one periodic collector task in the application lifespan."""
        if self._closing is not None:
            raise AttachmentUnavailableError("附件存储已关闭，请使用新的应用实例")
        self._closed = False
        if self._task is None:
            self._task = asyncio.create_task(self._sweep())

    async def close(self) -> None:
        """Join downloads, collection work and the collector task."""
        if self._closing is None:
            self._closed = True
            self._closing = asyncio.create_task(self._close())
        await settle(self._closing)

    async def _close(self) -> None:
        """Settle owned download and collection work before database release."""
        tasks = tuple(self._downloads.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None

    async def _sweep(self) -> None:
        """Retry bounded collection without dropping durable facts."""
        failures = 0
        while True:
            try:
                report = await self.collect(limit=SWEEP_BATCH)
            except Exception as exc:  # noqa: BLE001 - report and retry maintenance.
                failures += 1
                report_failure("Attachment collection", failures, exc)
                report = CollectionReport(failed=True)
            else:
                failures = 0
            caught_up = (
                report.removed_owners >= SWEEP_BATCH
                or report.removed_refs >= SWEEP_BATCH
                or report.removed_blobs >= SWEEP_BATCH
                or report.removed_files >= RECONCILE_BATCH
            )
            await asyncio.sleep(1 if caught_up else SWEEP_INTERVAL_MS // 1000)

    async def stage(
        self, chunks: AsyncIterable[bytes], name: str, *, image: bool = False
    ) -> Attachment:
        """Publish one bounded stream and create its 30-day upload lease."""
        return await self._publish(
            chunks,
            name,
            source="upload",
            owner=None,
            image=image,
        )

    async def read(self, identity: str) -> Attachment:
        """Read one reference and its content metadata without opening the file."""
        ref, blob = await self._read_row(_identity(identity))
        return _value(ref, blob)

    def open(self, identity: str) -> AttachmentContentContext:
        """Return one owned content context for a reference identity."""
        return AttachmentContentContext(self, identity)

    async def _open(self, identity: str) -> tuple[Attachment, BinaryIO]:
        """Open verified content and renew its source-specific retention."""
        ref, blob = await self._read_row(_identity(identity))
        try:
            handle = (self._directory / blob.path).open("rb")
        except FileNotFoundError as exc:
            reason = "附件内容已不可用"
            raise AttachmentError(reason) from exc
        if os.fstat(handle.fileno()).st_size != blob.size:
            handle.close()
            reason = "附件内容不完整"
            raise AttachmentError(reason)
        try:
            await self._touch(ref, blob)
        except Exception as exc:  # noqa: BLE001 - content remains readable.
            logger.warning("Attachment access renewal failed: {}", exc)
        return _value(ref, blob), handle

    async def _touch(self, ref: AttachmentRow, blob: AttachmentBlobRow) -> None:
        """Throttle access writes and extend the owning lease or cache window."""
        now = _now(self._clock)
        renew = (
            ref.last_accessed_at_ms is None
            or now - ref.last_accessed_at_ms >= ACCESS_TOUCH_MS
        )
        clear_retired = blob.retired_at_ms is not None
        if not renew and not clear_retired:
            return
        async with self._gate.write() as session:
            if renew:
                await session.execute(
                    update(AttachmentRow)
                    .where(
                        AttachmentRow.id == ref.id,
                        or_(
                            AttachmentRow.last_accessed_at_ms.is_(None),
                            AttachmentRow.last_accessed_at_ms < now - ACCESS_TOUCH_MS,
                        ),
                    )
                    .values(last_accessed_at_ms=now)
                )
                if ref.source == "cache":
                    await session.execute(
                        update(AttachmentOwnerRow)
                        .where(
                            AttachmentOwnerRow.ref_id == ref.id,
                            AttachmentOwnerRow.kind == "cache",
                        )
                        .values(expires_at_ms=_deadline(now, self._cache_ttl_ms))
                    )
                else:
                    await session.execute(
                        update(AttachmentOwnerRow)
                        .where(
                            AttachmentOwnerRow.ref_id == ref.id,
                            AttachmentOwnerRow.kind == "lease",
                        )
                        .values(expires_at_ms=now + UPLOAD_LEASE_MS)
                    )
            if clear_retired:
                await session.execute(
                    update(AttachmentBlobRow)
                    .where(AttachmentBlobRow.sha256 == blob.sha256)
                    .values(retired_at_ms=None)
                )

    async def list(
        self,
        *,
        after: str = "",
        limit: int = 100,
        source: Literal["upload", "cache"] | None = None,
    ) -> AttachmentPage:
        """Read one page of stored references in stable identity order."""
        if not 1 <= limit <= MAX_PAGE_SIZE or (
            after and _IDENTITY.fullmatch(after) is None
        ):
            reason = "附件分页参数无效"
            raise AttachmentError(reason)
        query = (
            select(AttachmentRow, AttachmentBlobRow)
            .join(AttachmentBlobRow, AttachmentBlobRow.sha256 == AttachmentRow.sha256)
            .where(AttachmentRow.id > after)
        )
        if source is not None:
            query = query.where(AttachmentRow.source == source)
        async with self._gate.read() as session:
            rows = (
                await session.execute(query.order_by(AttachmentRow.id).limit(limit))
            ).all()
        return AttachmentPage(
            items=tuple(_value(ref, blob) for ref, blob in rows),
            after=rows[-1][0].id if len(rows) == limit else None,
        )

    async def obtain(self, message_id: int, path: tuple[int, ...]) -> Attachment:
        """Resolve one platform media source and reuse or fill its cache lease."""
        if self._closed:
            reason = "附件下载已停止接纳"
            raise AttachmentUnavailableError(reason)
        live = await self._references.live_message_ids({message_id})
        if message_id not in live:
            reason = "消息历史已清理，不能再获取其中的附件引用"
            raise AttachmentError(reason)
        key = ".".join(map(str, path))
        cached = await self._cached(message_id, key)
        if cached is not None:
            return cached
        if self._closed:
            reason = "附件下载已停止接纳"
            raise AttachmentUnavailableError(reason)
        source = await self._media.media_source(message_id, path)
        download_key = (message_id, key)
        task = self._downloads.get(download_key)
        if task is None:
            if len(self._downloads) >= MAX_DOWNLOADS:
                reason = "附件下载繁忙，请稍后重试"
                raise AttachmentUnavailableError(reason)
            task = asyncio.create_task(self._fetch(message_id, key, source))
            self._downloads[download_key] = task
            task.add_done_callback(
                lambda finished: self._finished(download_key, finished)
            )
        return await asyncio.shield(task)

    def _finished(self, key: tuple[int, str], task: asyncio.Task[Attachment]) -> None:
        """Release capacity and report failures after all callers disconnect."""
        if self._downloads.get(key) is task:
            self._downloads.pop(key)
        if not task.cancelled() and (error := task.exception()) is not None:
            detail = (
                str(error)
                if isinstance(error, (AttachmentError, AttachmentUnavailableError))
                else type(error).__name__
            )
            logger.warning(
                "Attachment {}:{} download failed: {}; "
                "check the source, storage and logs before retrying",
                *key,
                detail,
            )

    async def _cached(self, message_id: int, path: str) -> Attachment | None:
        """Return one unexpired cache ref whose content is still available."""
        now = _now(self._clock)
        async with self._gate.read() as session:
            row = (
                await session.execute(
                    select(AttachmentRow, AttachmentBlobRow)
                    .join(
                        AttachmentOwnerRow,
                        AttachmentOwnerRow.ref_id == AttachmentRow.id,
                    )
                    .join(
                        AttachmentBlobRow,
                        AttachmentBlobRow.sha256 == AttachmentRow.sha256,
                    )
                    .where(
                        AttachmentOwnerRow.kind == "cache",
                        AttachmentOwnerRow.owner_id == str(message_id),
                        AttachmentOwnerRow.path == path,
                        AttachmentOwnerRow.expires_at_ms > now,
                    )
                    .limit(1)
                )
            ).first()
        if row is None:
            return None
        ref, blob = row
        target = self._directory / blob.path
        try:
            if target.stat().st_size != blob.size:
                return None
        except FileNotFoundError:
            return None
        return _value(ref, blob)

    async def _fetch(
        self, message_id: int, path: str, source: MediaSource
    ) -> Attachment:
        """Download one source once and associate a complete cache ref."""
        try:
            async with asyncio.timeout(DOWNLOAD_TIMEOUT):
                cached = await self._cached(message_id, path)
                if cached is not None:
                    return cached
                name = source.name or f"{message_id}-{path}"
                async with download.stream(source.url) as chunks:
                    return await self._publish(
                        chunks,
                        name,
                        source="cache",
                        owner=(message_id, path),
                        image=False,
                    )
        except (TimeoutError, httpx.HTTPError, OSError) as exc:
            reason = "附件获取暂时失败，请检查来源连接与存储后重试"
            raise AttachmentUnavailableError(reason) from exc

    async def stats(self) -> AttachmentStorage:
        """Read physical and logical totals without scanning the filesystem."""
        now = _now(self._clock)
        async with self._gate.read() as session:
            blobs = (
                await session.execute(
                    select(
                        func.count(),
                        func.coalesce(func.sum(AttachmentBlobRow.size), 0),
                    )
                )
            ).one()
            sources = dict(
                (
                    await session.execute(
                        select(AttachmentRow.source, func.count()).group_by(
                            AttachmentRow.source
                        )
                    )
                ).all()
            )
            owners = dict(
                (
                    await session.execute(
                        select(AttachmentOwnerRow.kind, func.count())
                        .where(AttachmentOwnerRow.expires_at_ms > now)
                        .group_by(AttachmentOwnerRow.kind)
                    )
                ).all()
            )
        return AttachmentStorage(
            observed_at_ms=now,
            content=FileUsage(files=blobs[0], bytes=blobs[1]),
            uploads=sources.get("upload", 0),
            cache=sources.get("cache", 0),
            leases=owners.get("lease", 0),
            cached=owners.get("cache", 0),
        )

    def _live(
        self,
        ref: AttachmentRow,
        latest_message: int | None,
        *,
        owner_live: bool,
        now: int,
    ) -> bool:
        """Evaluate one reference's source-specific retention."""
        if ref.source == "cache":
            return owner_live
        if latest_message is None:
            return owner_live
        if self._upload_ttl_ms is None:
            return True
        last_used = max(
            ref.created_at_ms,
            ref.last_accessed_at_ms or 0,
            latest_message,
        )
        return owner_live or last_used + self._upload_ttl_ms > now

    async def collect(  # noqa: C901, PLR0912, PLR0915 - one ordered sweep.
        self, *, limit: int = SWEEP_BATCH
    ) -> CollectionReport:
        """Run one bounded blob-level mark-and-sweep pass."""
        if not 1 <= limit <= MAX_SWEEP_BATCH:
            reason = "附件回收批次大小无效"
            raise AttachmentError(reason)
        now = _now(self._clock)
        removed_owners = 0
        removed_refs = 0
        removed_blobs = 0
        failed = False
        paths: list[str] = []
        async with self._gate.write() as session:
            removed_owners += _rowcount(
                await session.execute(
                    delete(AttachmentOwnerRow).where(
                        AttachmentOwnerRow.expires_at_ms <= now
                    )
                )
            )

            cache_ids = {
                int(value)
                for value in await session.scalars(
                    select(AttachmentOwnerRow.owner_id)
                    .where(AttachmentOwnerRow.kind == "cache")
                    .distinct()
                    .limit(limit)
                )
            }
            if cache_ids:
                try:
                    live = await self._references.live_message_ids(cache_ids)
                except Exception:  # noqa: BLE001 - retain cache until TTL on uncertainty.
                    live = None
                if live is not None:
                    if live:
                        removed_owners += _rowcount(
                            await session.execute(
                                delete(AttachmentOwnerRow).where(
                                    AttachmentOwnerRow.kind == "cache",
                                    AttachmentOwnerRow.owner_id.not_in(
                                        {str(value) for value in live}
                                    ),
                                )
                            )
                        )
                    else:
                        removed_owners += _rowcount(
                            await session.execute(
                                delete(AttachmentOwnerRow).where(
                                    AttachmentOwnerRow.kind == "cache"
                                )
                            )
                        )

            state = await session.get(AttachmentCollectorRow, 1)
            if state is None:
                state = AttachmentCollectorRow(id=1, blob_cursor="")
                session.add(state)
                await session.flush()
            blobs = (
                await session.scalars(
                    select(AttachmentBlobRow)
                    .where(AttachmentBlobRow.sha256 > state.blob_cursor)
                    .order_by(AttachmentBlobRow.sha256)
                    .limit(limit)
                )
            ).all()
            if not blobs:
                state.blob_cursor = ""
                blobs = (
                    await session.scalars(
                        select(AttachmentBlobRow)
                        .order_by(AttachmentBlobRow.sha256)
                        .limit(limit)
                    )
                ).all()
            if blobs:
                shas = [blob.sha256 for blob in blobs]
                refs = (
                    await session.scalars(
                        select(AttachmentRow)
                        .where(AttachmentRow.sha256.in_(shas))
                        .order_by(AttachmentRow.sha256, AttachmentRow.id)
                    )
                ).all()
                by_blob: dict[str, list[AttachmentRow]] = {}
                for ref in refs:
                    by_blob.setdefault(ref.sha256, []).append(ref)
                ref_ids = {ref.id for ref in refs}
                owner_live = set(
                    await session.scalars(
                        select(AttachmentOwnerRow.ref_id)
                        .where(
                            AttachmentOwnerRow.ref_id.in_(ref_ids),
                            AttachmentOwnerRow.expires_at_ms > now,
                        )
                        .distinct()
                    )
                )
                try:
                    latest = await self._references.latest_reference_times(ref_ids)
                except Exception:  # noqa: BLE001 - never delete on uncertain liveness.
                    latest = None
                    failed = True
                if latest is not None:
                    for blob in blobs:
                        blob_refs = by_blob.get(blob.sha256, [])
                        if any(
                            self._live(
                                ref,
                                latest.get(ref.id),
                                owner_live=ref.id in owner_live,
                                now=now,
                            )
                            for ref in blob_refs
                        ):
                            blob.retired_at_ms = None
                        elif blob.retired_at_ms is None:
                            blob.retired_at_ms = now
                        elif now - blob.retired_at_ms >= RETIRE_GRACE_MS:
                            ids = {ref.id for ref in blob_refs}
                            if ids:
                                await session.execute(
                                    delete(MessageAttachmentRow).where(
                                        MessageAttachmentRow.ref_id.in_(ids)
                                    )
                                )
                                await session.execute(
                                    delete(AttachmentOwnerRow).where(
                                        AttachmentOwnerRow.ref_id.in_(ids)
                                    )
                                )
                                await session.execute(
                                    delete(AttachmentRow).where(
                                        AttachmentRow.id.in_(ids)
                                    )
                                )
                            paths.append(blob.path)
                            await session.delete(blob)
                            removed_refs += len(ids)
                            removed_blobs += 1
                    state.blob_cursor = blobs[-1].sha256

        for path in paths:
            try:
                (self._directory / path).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning(
                    "Attachment content {} could not be removed: {}", path, exc
                )
        removed_files = await self._reconcile(now)
        return CollectionReport(
            removed_owners=removed_owners,
            removed_refs=removed_refs,
            removed_blobs=removed_blobs,
            removed_files=removed_files,
            failed=failed,
        )

    async def _reconcile(self, now: int) -> int:
        """Remove old unregistered files and temporary uploads after commit."""
        cutoff = now - RETIRE_GRACE_MS
        async with self._gate.read() as session:
            registered = set(await session.scalars(select(AttachmentBlobRow.path)))
        candidates = await asyncio.to_thread(self._scan_files, cutoff, registered)
        if not candidates:
            return 0
        removed = 0
        async with self._gate.write() as session:
            current = set(await session.scalars(select(AttachmentBlobRow.path)))
            for relative in candidates:
                if relative in current:
                    continue
                target = self._directory / relative
                try:
                    if not stat.S_ISREG(target.lstat().st_mode):
                        continue
                    target.unlink()
                    removed += 1
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    logger.warning(
                        "Attachment file {} could not be removed: {}",
                        relative,
                        exc,
                    )
        return removed

    def _scan_files(self, cutoff: int, registered: set[str]) -> Sequence[str]:
        """List bounded old regular files outside the registered path set."""
        candidates: list[str] = []
        for root, _directories, names in os.walk(self._directory, followlinks=False):
            for name in names:
                path = Path(root) / name
                relative = path.relative_to(self._directory).as_posix()
                if relative in registered:
                    continue
                try:
                    value = path.lstat()
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(value.st_mode):
                    continue
                if value.st_mtime_ns // 1_000_000 >= cutoff:
                    continue
                candidates.append(relative)
                if len(candidates) >= RECONCILE_BATCH:
                    return sorted(candidates)
        return sorted(candidates)

    async def _read_row(self, identity: str) -> tuple[AttachmentRow, AttachmentBlobRow]:
        """Read the joined ref and blob rows for one exact identity."""
        async with self._gate.read() as session:
            row = (
                await session.execute(
                    select(AttachmentRow, AttachmentBlobRow)
                    .join(
                        AttachmentBlobRow,
                        AttachmentBlobRow.sha256 == AttachmentRow.sha256,
                    )
                    .where(AttachmentRow.id == identity)
                )
            ).first()
        if row is None:
            reason = "附件不存在"
            raise AttachmentError(reason)
        return row[0], row[1]

    async def _publish(  # noqa: PLR0915 - one ordered publication transaction.
        self,
        chunks: AsyncIterable[bytes],
        name: str,
        *,
        source: Literal["upload", "cache"],
        owner: tuple[int, str] | None,
        image: bool,
    ) -> Attachment:
        """Publish content and create one ref plus its lease or cache owner."""
        name = _name(name)
        self._directory.mkdir(parents=True, exist_ok=True)
        temporary_dir = self._directory / "tmp"
        temporary_dir.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=temporary_dir, prefix=".upload-")
        size = 0
        digest = hashlib.sha256()
        prefix = b""
        published = False
        try:
            with os.fdopen(descriptor, "wb") as output:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_ATTACHMENT_SIZE:
                        reason = "附件不能超过 32 MiB"
                        raise AttachmentError(reason)  # noqa: TRY301
                    prefix = (prefix + chunk[:32])[:32]
                    digest.update(chunk)
                    output.write(chunk)
                if not size:
                    reason = "附件不能为空"
                    raise AttachmentError(reason)  # noqa: TRY301
                media_type = files.media_type(prefix)
                if image and not media_type.startswith("image/"):
                    reason = "该附件不是可显示的图片"
                    raise AttachmentError(reason)  # noqa: TRY301
                output.flush()
                os.fsync(output.fileno())
            sha256 = digest.hexdigest()
            now = _now(self._clock)
            async with self._gate.write() as session:
                blob = await session.get(AttachmentBlobRow, sha256)
                if blob is None:
                    path = f"blobs/{sha256}"
                    target = self._directory / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    blob = AttachmentBlobRow(
                        sha256=sha256,
                        path=path,
                        size=size,
                        media_type=media_type,
                        created_at_ms=now,
                    )
                    session.add(blob)
                    await session.flush()
                    Path(temporary).replace(target)
                    files.sync(target.parent)
                    published = True
                else:
                    target = self._directory / blob.path
                    if not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        Path(temporary).replace(target)
                        files.sync(target.parent)
                        published = True
                reference = AttachmentRow(
                    id=os.urandom(16).hex(),
                    sha256=sha256,
                    name=name,
                    source=source,
                    created_at_ms=now,
                    last_accessed_at_ms=now,
                )
                session.add(reference)
                await session.flush()
                if owner is None:
                    session.add(
                        AttachmentOwnerRow(
                            ref_id=reference.id,
                            kind="lease",
                            owner_id="",
                            path="",
                            expires_at_ms=now + UPLOAD_LEASE_MS,
                        )
                    )
                else:
                    message_id, segment_path = owner
                    await session.execute(
                        delete(AttachmentOwnerRow).where(
                            AttachmentOwnerRow.kind == "cache",
                            AttachmentOwnerRow.owner_id == str(message_id),
                            AttachmentOwnerRow.path == segment_path,
                        )
                    )
                    session.add(
                        AttachmentOwnerRow(
                            ref_id=reference.id,
                            kind="cache",
                            owner_id=str(message_id),
                            path=segment_path,
                            expires_at_ms=_deadline(now, self._cache_ttl_ms),
                        )
                    )
            return _value(reference, blob)
        except BaseException:
            if published:
                logger.warning(
                    "Attachment publication did not commit; content retained, "
                    "check metadata before cleanup"
                )
            raise
        finally:
            Path(temporary).unlink(missing_ok=True)
