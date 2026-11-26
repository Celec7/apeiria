"""Publish verified, immutable frontend archives behind one atomic active pointer."""

import hashlib
import json
import os
import re
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from typing import IO, BinaryIO
from urllib.parse import urlsplit

from apeiria.files import locked, write

CONTROL_BOUNDARY = 32
MAX_ARCHIVE = 50 * 1024 * 1024
MAX_FILE = 20 * 1024 * 1024
MAX_FILES = 2000
MAX_MANIFEST = 256 * 1024
MANIFEST = "webui-manifest.json"
DIGEST = re.compile(r"^[0-9a-f]{64}$")
LOCAL_BUILD = Path(__file__).resolve().parents[1] / "webui/dist"


class FrontendError(ValueError):
    """Reject an incomplete, incompatible or unavailable frontend release."""


@dataclass(frozen=True)
class Release:
    """Identify verified content independently of browser adoption."""

    id: str
    backend_version: str
    files: dict[str, str]
    source_revision: str | None = None


def _relative(name: str) -> Path:
    """Require a canonical relative POSIX file name without ambiguous aliases."""
    if not isinstance(name, str):
        raise FrontendError("前端发布路径必须是字符串")
    path = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or "\x00" in name
        or path.is_absolute()
        or ".." in path.parts
        or str(path) != name
        or name == "."
        or any(ord(character) < CONTROL_BOUNDARY for character in name)
    ):
        raise FrontendError("前端发布包包含无效路径")
    return Path(*path.parts)


def _read(path: Path, limit: int) -> bytes:
    """Read a bounded regular file without following its final symlink."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise FrontendError("前端文件必须是普通文件")
        content = handle.read(limit + 1)
    if len(content) > limit:
        raise FrontendError("前端文件超过大小限制")
    return content


def _files(directory: Path) -> dict[str, bytes]:
    """Collect a bounded ordinary build tree while refusing symlink directories."""
    result = {}
    total = 0
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise FrontendError("前端构建目录不允许符号链接")
        if path.is_dir():
            continue
        name = path.relative_to(directory).as_posix()
        _relative(name)
        if name == MANIFEST:
            continue
        content = _read(path, MAX_FILE)
        total += len(content)
        if len(result) >= MAX_FILES or total > MAX_ARCHIVE:
            raise FrontendError("前端构建文件过多或内容过大")
        result[name] = content
    return result


class _References(HTMLParser):
    """Check entry references without guessing hashed Vite asset names."""

    def __init__(self, files: dict[str, str]) -> None:
        """Bind declared files and track the presence of an external module."""
        super().__init__(convert_charrefs=True)
        self.files = files
        self.module = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Require relative declared script and link targets and reject base changes."""
        values = dict(attrs)
        if tag == "base":
            raise FrontendError("前端入口不允许覆盖资源基路径")
        field = "src" if tag == "script" else "href" if tag == "link" else None
        target = values.get(field) if field else None
        if target is None:
            return
        try:
            parsed = urlsplit(target)
        except ValueError as exc:
            raise FrontendError("前端入口资源路径无效") from exc
        if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
            raise FrontendError("前端入口资源必须使用包内相对路径")
        name = target.removeprefix("./")
        _relative(name)
        if name not in self.files:
            raise FrontendError("前端入口引用了未声明的资源")
        if tag == "script" and values.get("type") == "module":
            self.module = True


def _manifest(content: bytes, *, backend_version: str | None = None) -> dict[str, str]:
    """Validate file declarations and optional target-backend compatibility."""
    try:
        value = json.loads(content)
    except (ValueError, UnicodeError) as exc:
        message = "前端发布清单不是有效的 JSON"
        raise FrontendError(message) from exc
    if (
        not isinstance(value, dict)
        or value.get("schema") != 1
        or not isinstance(value.get("backend_version"), str)
        or (backend_version is not None and value["backend_version"] != backend_version)
        or (
            value.get("source_revision") is not None
            and (
                not isinstance(value["source_revision"], str)
                or not re.fullmatch(r"[0-9a-f]{40}", value["source_revision"])
            )
        )
    ):
        raise FrontendError("前端清单格式无效或与当前后端版本不兼容")
    files = value.get("files")
    if not isinstance(files, dict) or not 1 < len(files) <= MAX_FILES:
        raise FrontendError("前端发布清单缺少完整文件列表")
    for name, digest in files.items():
        _relative(name)
        if (
            name == MANIFEST
            or not isinstance(digest, str)
            or not DIGEST.fullmatch(digest)
        ):
            raise FrontendError("前端发布清单的文件摘要无效")
    if "index.html" not in files:
        message = "前端发布清单缺少 index.html"
        raise FrontendError(message)
    return files


def _validate(
    directory: Path,
    release_id: str,
    *,
    backend_version: str | None = None,
    source_revision: str | None = None,
) -> Release:
    """Verify every declared byte, reject undeclared files and validate entry links."""
    raw = _read(directory / MANIFEST, MAX_MANIFEST)
    files = _manifest(raw, backend_version=backend_version or version("apeiria_bot"))
    metadata = json.loads(raw)
    if (
        source_revision is not None
        and metadata.get("source_revision") != source_revision
    ):
        raise FrontendError("管理界面包与目标源码提交不匹配")
    content = _files(directory)
    if set(files) != set(content) or any(
        hashlib.sha256(content[name]).hexdigest() != digest
        for name, digest in files.items()
    ):
        raise FrontendError("前端发布文件缺失、未声明或摘要不匹配")
    try:
        parser = _References(files)
        parser.feed(content["index.html"].decode("utf-8"))
        parser.close()
    except UnicodeError as exc:
        message = "前端入口必须使用 UTF-8"
        raise FrontendError(message) from exc
    if not parser.module:
        raise FrontendError("前端入口缺少模块脚本")
    return Release(
        release_id, metadata["backend_version"], files, metadata.get("source_revision")
    )


def pack(directory: Path, archive: Path, *, source_revision: str | None = None) -> str:
    """Create a reproducible ZIP with hashes for all files in a relative build.

    The output must be outside the build directory and must not already exist.
    Returns the SHA-256 of the complete archive for download verification.
    """
    if archive.resolve().is_relative_to(directory.resolve()):
        raise FrontendError("前端发布包必须写在构建目录之外")
    content = _files(directory)
    manifest = json.dumps(
        {
            "schema": 1,
            "backend_version": version("apeiria_bot"),
            "source_revision": source_revision,
            "files": {
                name: hashlib.sha256(raw).hexdigest() for name, raw in content.items()
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    if len(manifest) > MAX_MANIFEST:
        raise FrontendError("前端发布清单过大")
    _manifest(manifest, backend_version=version("apeiria_bot"))
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=archive.parent, prefix=".webui-pack-"
    ) as temporary:
        staged = Path(temporary) / "release.zip"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as package:
            for name, raw in sorted({**content, MANIFEST: manifest}.items()):
                info = zipfile.ZipInfo(name)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                package.writestr(info, raw)
        raw = _read(staged, MAX_ARCHIVE)
        # Installation performs the same structural verification before publication.
        frontend = Frontend(Path(temporary) / "verify")
        release = frontend.prepare(staged)
        write(archive, raw, replace=False)
        return release.id


def _copy_member(source: IO[bytes], output: BinaryIO, total: int) -> int:
    """Copy one member while counting actual bytes against both bounds."""
    written = 0
    while chunk := source.read(64 * 1024):
        written += len(chunk)
        total += len(chunk)
        if written > MAX_FILE or total > MAX_ARCHIVE:
            message = "前端发布包解压后超过大小限制"
            raise FrontendError(message)
        output.write(chunk)
    output.flush()
    os.fsync(output.fileno())
    return total


def _extract(archive: Path, destination: Path) -> None:
    """Extract bounded unique regular entries into a new private directory."""
    total = 0
    seen = set()
    try:
        with zipfile.ZipFile(archive) as package:
            members = package.infolist()
            if len(members) > MAX_FILES + 1:
                raise FrontendError("前端发布包文件过多")
            for member in members:
                name = member.orig_filename
                relative = _relative(name[:-1] if member.is_dir() else name)
                if name in seen:
                    raise FrontendError("前端发布包包含重复路径")
                seen.add(name)
                mode = stat.S_IFMT(member.external_attr >> 16)
                if mode not in {0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG}:
                    raise FrontendError("前端发布包只允许普通文件和目录")
                if member.is_dir():
                    continue
                if member.file_size > MAX_FILE:
                    raise FrontendError("前端发布包解压后超过大小限制")
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                output = target.open("xb")
                try:
                    with output, package.open(member) as source:
                        total = _copy_member(source, output, total)
                except BaseException:
                    target.unlink(missing_ok=True)
                    raise
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        message = "前端发布包不是支持的完整 ZIP 文件"
        raise FrontendError(message) from exc


def _sync_directory(directory: Path) -> None:
    """Persist one directory entry set before publishing the active pointer."""
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class Frontend:
    """Validate and retain one archive at a time for stable updates."""

    def __init__(self, root: Path) -> None:
        """Locate the private archive cache without creating files."""
        self.root = root / "data/webui"
        self.releases = self.root / "releases"

    def prepare(
        self,
        archive: Path,
        *,
        sha256: str | None = None,
        backend_version: str | None = None,
        source_revision: str | None = None,
    ) -> Release:
        """Verify archive bytes and target metadata before retaining the release.

        The release directory is content-addressed and reusable. Selection of a
        runtime frontend is performed by the update transaction, not here.
        """
        raw = _read(archive, MAX_ARCHIVE)
        digest = hashlib.sha256(raw).hexdigest()
        if sha256 is not None and (not DIGEST.fullmatch(sha256) or sha256 != digest):
            message = "前端发布包 SHA-256 不匹配"
            raise FrontendError(message)
        with locked(self.root / "preparation", blocking=False):
            self.releases.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                dir=self.root, prefix=".staging-"
            ) as temporary:
                staging = Path(temporary)
                source = staging / "source.zip"
                source.write_bytes(raw)
                content = staging / "content"
                content.mkdir()
                _extract(source, content)
                release = _validate(
                    content,
                    digest,
                    backend_version=backend_version,
                    source_revision=source_revision,
                )
                target = self.releases / digest
                if target.is_symlink():
                    raise FrontendError("前端发布目录不能是符号链接")
                if target.exists():
                    _validate(
                        target,
                        digest,
                        backend_version=backend_version,
                        source_revision=source_revision,
                    )
                else:
                    for directory in [*content.rglob("*"), content]:
                        if directory.is_dir():
                            _sync_directory(directory)
                    content.rename(target)
                    _sync_directory(self.releases)
        return release
