"""Inspect an exact application checkout without switching or resetting its files."""

import asyncio
import hashlib
import os
import stat
from pathlib import Path

from apeiria.process import run
from apeiria.updates.types import (
    Branch,
    Change,
    Commit,
    Preview,
    Reference,
    Snapshot,
    UpdateError,
)

MAX_FILES = 10000
MAX_REF_LENGTH = 1024
MAX_PAGE_SIZE = 100
MAX_BYTES = 256 * 1024 * 1024
READ_TIMEOUT = 30
PROTECTED = ("data", ".apeiria", ".venv")
GIT_ENV: dict[str, str | None] = {
    "GIT_DIR": None,
    "GIT_WORK_TREE": None,
    "GIT_INDEX_FILE": None,
    "GIT_COMMON_DIR": None,
    "GIT_NAMESPACE": None,
    "GIT_OBJECT_DIRECTORY": None,
    "GIT_ALTERNATE_OBJECT_DIRECTORIES": None,
    "GIT_CONFIG_COUNT": None,
    "GIT_CONFIG_PARAMETERS": None,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_PAGER": "cat",
}


def paths(value: str) -> list[str]:
    """Split native NUL records and refuse filenames lost during UTF-8 decoding."""
    records = value.rstrip("\0").split("\0") if value else []
    if any("\ufffd" in path for path in records):
        reason = "Git 路径无法准确表示为 UTF-8，不能生成可靠预览"
        raise UpdateError(reason)
    return records


def _changes(value: str, *, worktree: bool) -> tuple[Change, ...]:
    """Decode NUL-delimited status including rename source paths."""
    parts = iter(paths(value))
    result = []
    for part in parts:
        if worktree:
            code, path = part[:2], part[3:]
            original = next(parts) if "R" in code or "C" in code else None
        else:
            code, path = part, next(parts)
            original = None
        result.append(Change(status=code, path=path, original=original))
    return tuple(result)


def overlap(left: str, right: str) -> bool:
    """Compare Git-relative path ancestry without matching sibling prefixes."""
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def _stamp(path: Path) -> tuple[int, ...] | None:
    """Compare content-relevant metadata without treating read access as an edit."""
    try:
        value = path.lstat()
    except FileNotFoundError:
        return None
    return (
        value.st_mode,
        value.st_dev,
        value.st_ino,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _file(path: Path, budget: int) -> tuple[tuple[int, ...] | None, int, bytes]:
    """Hash one ordinary file or link without following its final symlink."""
    initial = _stamp(path)
    if initial is None:
        return None, budget, b"missing\0"
    content = hashlib.sha256()
    mode = initial[0]
    if stat.S_ISLNK(mode):
        content.update(os.fsencode(path.readlink()))
    elif stat.S_ISREG(mode):
        if initial[3] > budget:
            reason = "改动文件超过 256 MiB 快照预算，不能生成可靠预览"
            raise UpdateError(reason)
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                reason = "工作区文件类型已改变，请重新预览"
                raise UpdateError(reason)
            while block := stream.read(65536):
                budget -= len(block)
                if budget < 0:
                    reason = "改动文件超过快照预算，请重新检查工作区"
                    raise UpdateError(reason)
                content.update(block)
    else:
        reason = "工作区包含特殊文件或子模块，请手动处理后更新"
        raise UpdateError(reason)
    return initial, budget, str(mode).encode() + b"\0" + content.digest()


def check_parent(root: Path, path: Path) -> None:
    """Refuse symlinked parents before reading a Git-relative changed file."""
    parent = root
    for component in path.relative_to(root).parts[:-1]:
        parent /= component
        value = _stamp(parent)
        if value is None:
            return
        if not stat.S_ISDIR(value[0]):
            reason = "改动路径包含符号链接或非目录父路径，请手动处理后更新"
            raise UpdateError(reason)


class Repository:
    """Own bounded Git queries scoped to the application's exact worktree root."""

    def __init__(self, root: Path) -> None:
        """Keep the selected application directory without discovering a parent repo."""
        self.root = root.resolve()

    async def _git(self, *arguments: str, budget: int = READ_TIMEOUT) -> str:
        """Run a finite noninteractive query without inheriting Git path overrides."""
        try:
            async with asyncio.timeout(budget):
                result = await run(
                    ["git", "-c", "core.fsmonitor=false", *arguments],
                    cwd=self.root,
                    env=GIT_ENV,
                )
        except (OSError, TimeoutError) as exc:
            reason = "Git 命令无法完成，请检查仓库、网络或运行环境"
            raise UpdateError(reason) from exc
        if result.returncode:
            # Native stderr may contain credential-bearing remote URLs.
            reason = f"Git {arguments[0]} 失败（退出码 {result.returncode}）"
            raise UpdateError(reason)
        return result.stdout

    async def _check(self) -> None:
        """Require this directory to be a checkout, including linked worktrees."""
        top = (await self._git("rev-parse", "--show-toplevel")).removesuffix("\n")
        if Path(top).resolve() != self.root:
            reason = "应用目录必须是 Git 工作区根目录，不能更新上层仓库"
            raise UpdateError(reason)

    async def _state(self) -> tuple[str, str, str, str]:
        """Read identities and index state using NUL-safe native formats."""
        head = (await self._git("rev-parse", "--verify", "HEAD^{commit}")).strip()
        branch = (await self._git("branch", "--show-current")).removesuffix("\n")
        status = await self._git(
            "status", "--porcelain=v1", "-z", "--untracked-files=all"
        )
        index = await self._git("ls-files", "--stage", "-z")
        entries = paths(index)
        flags = paths(await self._git("ls-files", "-v", "-z"))
        if any(entry.startswith("160000 ") for entry in entries):
            reason = "应用更新暂不支持子模块工作区，请使用 Git 手动处理"
            raise UpdateError(reason)
        if any(entry[0].islower() or entry.startswith("S ") for entry in flags):
            reason = "索引包含隐藏改动或稀疏检出标记，不能生成可靠更新快照"
            raise UpdateError(reason)
        return head, branch, status, index

    async def status(self) -> Snapshot:
        """Fingerprint real dirty bytes and reject files changing during inspection."""
        await self._check()
        before = await self._state()
        head, branch, status, _ = before
        changes = _changes(status, worktree=True)
        if len(changes) > MAX_FILES:
            reason = "工作区改动文件过多，无法生成更新快照"
            raise UpdateError(reason)
        digest = hashlib.sha256()
        for item in before:
            raw = item.encode()
            digest.update(len(raw).to_bytes(8, "big") + raw)
        observed = []
        budget = MAX_BYTES
        for change in changes:
            names = [change.path, *([change.original] if change.original else [])]
            for name in dict.fromkeys(names):
                path = self.root / name
                check_parent(self.root, path)
                initial, budget, content = _file(path, budget)
                digest.update(name.encode() + b"\0" + content)
                observed.append((path, initial))
        if any(_stamp(path) != initial for path, initial in observed):
            reason = "工作区文件在预览期间变化，请重新预览"
            raise UpdateError(reason)
        if await self._state() != before:
            reason = "Git 状态在预览期间变化，请重新预览"
            raise UpdateError(reason)
        return Snapshot(
            head=head,
            branch=branch or None,
            changes=changes,
            revision=digest.hexdigest(),
        )

    async def refs(self) -> tuple[Reference, ...]:
        """Read local refs without fetching or displaying credential-bearing URLs."""
        await self._check()
        output = await self._git(
            "for-each-ref",
            "--format=%(refname)%00%(objectname)%00%(symref)",
            "refs/heads",
            "refs/remotes",
            "refs/tags",
        )
        result = []
        for line in output.removesuffix("\n").split("\n"):
            if not line:
                continue
            name, identity, symbolic = line.split("\0")
            if symbolic:
                continue
            kind = (
                "branch"
                if name.startswith("refs/heads/")
                else "tag"
                if name.startswith("refs/tags/")
                else "remote"
            )
            result.append(Reference(name=name, kind=kind, object_id=identity))
        return tuple(result)

    async def refresh(self, remote: str = "origin") -> None:
        """Explicitly fetch one configured remote without changing HEAD or files."""
        await self._check()
        remotes = (await self._git("remote")).removesuffix("\n").split("\n")
        if remote not in remotes or remote.startswith("-"):
            reason = "请选择仓库中已有的远端名称"
            raise UpdateError(reason)
        await self._git(
            "fetch",
            "--prune",
            "--tags",
            "--no-recurse-submodules",
            "--",
            remote,
            budget=120,
        )

    async def commit(self, target: str) -> Commit:
        """Resolve a branch, tag or commit to an exact commit without option parsing."""
        await self._check()
        if (
            not target
            or target.startswith("-")
            or "\0" in target
            or len(target) > MAX_REF_LENGTH
        ):
            reason = "Git 目标引用无效"
            raise UpdateError(reason)
        identity = (
            await self._git(
                "rev-parse", "--verify", "--end-of-options", target + "^{commit}"
            )
        ).strip()
        output = await self._git(
            "show", "-s", "--format=%H%x00%ct%x00%s", identity, "--"
        )
        identity, timestamp, subject = output.rstrip("\n").split("\0", 2)
        return Commit(id=identity, subject=subject, timestamp=int(timestamp))

    async def history(
        self, target: str = "HEAD", *, offset: int = 0, limit: int = 20
    ) -> tuple[Commit, ...]:
        """Page target history with stable immutable IDs and explicit bounds."""
        if offset < 0 or not 1 <= limit <= MAX_PAGE_SIZE:
            reason = "提交历史分页范围无效"
            raise UpdateError(reason)
        commit = await self.commit(target)
        output = await self._git(
            "log",
            f"--skip={offset}",
            f"--max-count={limit}",
            "--format=%H%x00%ct%x00%s",
            commit.id,
            "--",
        )
        return tuple(
            Commit(id=identity, timestamp=int(timestamp), subject=subject)
            for identity, timestamp, subject in (
                line.split("\0", 2)
                for line in output.removesuffix("\n").split("\n")
                if line
            )
        )

    async def preview(self, target: str) -> Preview:
        """Compare exact commits and expose data and untracked-file overwrite risks."""
        source = await self.status()
        commit = await self.commit(target)
        branch = await self._branch(target, commit.id)
        if branch is None:
            symbolic = await self._symbolic(target)
            if (
                symbolic.startswith("refs/tags/")
                and source.branch
                and await self._is_ancestor(source.head, commit.id)
            ):
                branch = Branch(name=source.branch, head=source.head)
        counts = (
            await self._git(
                "rev-list",
                "--left-right",
                "--count",
                source.head + "..." + commit.id,
                "--",
            )
        ).split()
        changes = _changes(
            await self._git(
                "diff",
                "--name-status",
                "--no-renames",
                "-z",
                source.head,
                commit.id,
                "--",
            ),
            worktree=False,
        )
        tree = paths(await self._git("ls-tree", "-r", "-z", commit.id))
        tree_paths = [entry.split("\t", 1)[1] for entry in tree]
        submodules = tuple(
            entry.split("\t", 1)[1] for entry in tree if entry.startswith("160000 ")
        )
        protected = tuple(
            path
            for path in tree_paths
            if any(overlap(path, name) for name in PROTECTED)
        )
        untracked = [change.path for change in source.changes if change.status == "??"]
        conflicts = tuple(
            path
            for path in untracked
            if any(overlap(path, candidate) for candidate in tree_paths)
        )
        if (await self.status()).revision != source.revision:
            reason = "工作区在预览期间变化，请重新预览"
            raise UpdateError(reason)
        return Preview(
            source=source,
            target=commit,
            outgoing=int(counts[0]),
            incoming=int(counts[1]),
            changes=changes,
            protected_paths=protected,
            submodules=submodules,
            untracked_conflicts=conflicts,
            branch=branch,
        )

    async def _symbolic(self, target: str) -> str:
        """Resolve a target to its symbolic ref name without guessing."""
        return (
            await self._git(
                "rev-parse",
                "--symbolic-full-name",
                "--verify",
                "--end-of-options",
                target,
            )
        ).removesuffix("\n")

    async def _is_ancestor(self, older: str, newer: str) -> bool:
        """Report whether one exact commit can be fast-forwarded to another."""
        try:
            await self._git("merge-base", "--is-ancestor", older, newer)
        except UpdateError:
            return False
        return True

    async def _branch(self, target: str, identity: str) -> Branch | None:
        """Resolve branch intent while preserving explicit commit and tag targets."""
        name = await self._symbolic(target)
        if name.startswith("refs/heads/"):
            return Branch(name=name.removeprefix("refs/heads/"), head=identity)
        if not name.startswith("refs/remotes/"):
            return None
        remotes = (await self._git("remote")).removesuffix("\n").split("\n")
        remote = next(
            (
                item
                for item in sorted(remotes, key=len, reverse=True)
                if item and name.startswith("refs/remotes/" + item + "/")
            ),
            None,
        )
        if remote is None:
            reason = "远端分支缺少对应远端配置，请选择具体提交"
            raise UpdateError(reason)
        local = name.removeprefix("refs/remotes/" + remote + "/")
        references = await self.refs()
        old = next(
            (
                item.object_id
                for item in references
                if item.name == "refs/heads/" + local
            ),
            None,
        )
        return Branch(name=local, head=old, upstream=name)
