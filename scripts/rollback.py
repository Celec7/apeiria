#!/usr/bin/env python3
"""Roll back one interrupted update without importing the installed application.

Run this script with a Python that can still start, after the affected service is
stopped. It selects one retained operation, switches the Git checkout, and
restores the SQLite backup only before the new instance served traffic.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Generator
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple, NoReturn

IDENTITY_LENGTH = 32
ROLLBACK_STATUSES = {"failed", "interrupted", "starting", "partial", "succeeded"}
# Keep operation-summary fields compatible with the resilient recovery evidence split.
EVIDENCE_FIELDS = (
    "candidate",
    "database_path",
    "runtime_entered",
    "rollback",
    "frontend.previous_release",
)


class _Steps(NamedTuple):
    source: str
    database: Path
    backup: Path | None
    intent: dict[str, Any]


def _say(message: str) -> None:
    """Write one line without depending on the application logger."""
    sys.stdout.write(message + "\n")


def _fail(message: str) -> NoReturn:
    """Stop with a stable operator-facing reason."""
    raise SystemExit(message)


def _operation(home: Path, identity: str | None) -> tuple[str, dict[str, Any]]:
    """Read one retained operation or the pending startup identity."""
    if identity is None:
        marker = home / "data/database/updates/pending"
        if not marker.is_file():
            _fail(
                "缺少操作标识，也没有待处理的启动标记；"
                f"请从 {home / 'data/updates'} 选择操作目录并使用 --id"
            )
        identity = marker.read_text().strip()
    if len(identity) != IDENTITY_LENGTH or any(
        char not in "0123456789abcdef" for char in identity
    ):
        _fail("更新操作标识无效")
    folder = home / "data/updates" / identity
    path = folder / "operation.json"
    try:
        operation = json.loads(path.read_text())
    except OSError, ValueError:
        _fail(f"无法读取更新操作：{path}")
    if not isinstance(operation, dict) or operation.get("id") != identity:
        _fail("更新操作记录格式无效")
    _merge_evidence(folder, operation)
    return identity, operation


def _merge_evidence(folder: Path, operation: dict[str, Any]) -> None:
    """Read additional evidence while allowing records written by older releases."""
    try:
        evidence = json.loads((folder / "evidence.json").read_bytes())
    except FileNotFoundError:
        return
    except ValueError:
        _fail("更新操作证据格式无效")
    if not isinstance(evidence, dict):
        _fail("更新操作证据格式无效")
    for key in EVIDENCE_FIELDS:
        if key not in evidence:
            continue
        parent, separator, name = key.partition(".")
        if not separator:
            operation[parent] = evidence[key]
        elif isinstance(operation.get(parent), dict):
            operation[parent][name] = evidence[key]


def _database(home: Path, operation: dict[str, Any]) -> Path:
    """Use the database backed up by the operation, with a legacy config fallback."""
    recorded = operation.get("database_path")
    if isinstance(recorded, str):
        return (home / recorded).resolve()
    try:
        # Deferred so a broken PyYAML install cannot block the other recovery paths.
        import yaml
    except ImportError:
        _fail("回滚需要 PyYAML 读取 data/config.yaml")
    try:
        snapshot = yaml.safe_load((home / "data/config.yaml").read_text())
        configured = snapshot["apeiria"].get("database", "data/apeiria.db")
    except OSError, AttributeError, KeyError, TypeError, ValueError, yaml.YAMLError:
        _fail("无法读取 data/config.yaml 中的数据库路径")
    return (home / configured).resolve()


def _restore_database(source: Path, target: Path, *, dry_run: bool) -> None:
    """Replace SQLite and its old sidecars while the offline lease is held."""
    if dry_run:
        _say(f"将恢复数据库：{source} -> {target}")
        return
    with source.open("rb") as incoming:
        _atomic_file(target, incoming=incoming)
    for suffix in ("-wal", "-shm", "-journal"):
        target.with_name(target.name + suffix).unlink(missing_ok=True)
    _say(f"数据库已恢复到更新前备份：{target}")


@contextmanager
def _exclusive(path: Path) -> Generator[None]:
    """Use the same sibling lock file as the application writer or database."""
    with path.open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _fail(f"资源仍在使用，请停服并等待正在执行的操作：{path.name}")
        yield


@contextmanager
def _offline(home: Path, database: Path, *, read_frontend: bool) -> Generator[None]:
    """Exclude database access and independent frontend publication during recovery."""
    with ExitStack() as leases:
        leases.enter_context(_exclusive(database.with_name(database.name + ".lock")))
        if database.is_file() and database.stat().st_nlink > 1:
            _fail("数据库存在硬链接别名，请先核对离线范围")
        frontend = home / "data/webui"
        if read_frontend and frontend.is_dir():
            leases.enter_context(_exclusive(frontend / "active.lock"))
        yield


def _atomic_file(
    path: Path, *, content: bytes = b"", incoming: BinaryIO | None = None
) -> None:
    """Publish a complete record, pointer, or database through an atomic replace."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            if incoming is None:
                stream.write(content)
            else:
                shutil.copyfileobj(incoming, stream)
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)


def _save(home: Path, identity: str, operation: dict[str, Any]) -> None:
    """Retain one rollback checkpoint without importing the target application."""
    folder = home / "data/updates" / identity
    values = dict(operation)
    evidence = {}
    for key in EVIDENCE_FIELDS:
        parent, separator, name = key.partition(".")
        if separator:
            nested = values.get(parent)
            if isinstance(nested, dict):
                values[parent] = nested = dict(nested)
        else:
            nested = values
        if isinstance(nested, dict):
            value = nested.pop(name if separator else parent, None)
            if value is not None:
                evidence[key] = value
    record = json.dumps(values, ensure_ascii=False).encode()
    material = json.dumps(evidence).encode()
    if operation["rollback"]["status"] == "completed":
        _atomic_file(folder / "operation.json", content=record)
        _atomic_file(folder / "evidence.json", content=material)
    else:
        _atomic_file(folder / "evidence.json", content=material)
        _atomic_file(folder / "operation.json", content=record)


def _frontend_source(
    home: Path, operation: dict[str, Any]
) -> tuple[Path, str | None] | None:
    """Verify the current frontend and resolve the operation's original selection."""
    interface = operation.get("frontend")
    if not isinstance(interface, dict):
        return None
    revision = interface.get("revision")
    if not isinstance(revision, str):
        return None
    active = home / "data/webui/active"
    current = active.read_bytes() if active.is_file() else b""
    if hashlib.sha256(current).hexdigest() == revision:
        return None
    package = interface.get("package")
    selected = package.get("sha256") if isinstance(package, dict) else None
    if not isinstance(selected, str) or current != selected.encode():
        _fail("当前管理界面与该操作不符，请检查后续发布")
    previous = interface.get("previous_release")
    if revision == hashlib.sha256(b"").hexdigest():
        return active, None
    if (
        not isinstance(previous, str)
        or re.fullmatch(r"[0-9a-f]{64}", previous) is None
        or hashlib.sha256(previous.encode()).hexdigest() != revision
        or not (active.parent / "releases" / previous).is_dir()
    ):
        _fail("原管理界面发布缺失，请核对升级记录并恢复原发布文件")
    return active, previous


def _git_source(home: Path, operation: dict[str, Any]) -> str:
    """Resolve the exact recorded source and refuse to change a later checkout."""
    preview = operation.get("preview")
    source = preview.get("source") if isinstance(preview, dict) else None
    head = source.get("head") if isinstance(source, dict) else None
    if not isinstance(head, str) or re.fullmatch("[0-9a-f]{40}", head) is None:
        _fail("操作记录缺少可回滚的源码提交")
    target = preview.get("target") if isinstance(preview, dict) else None
    if isinstance(target, dict):
        result = subprocess.run(
            ["git", "-C", str(home), "rev-parse", "--verify", "HEAD"],
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode or result.stdout.strip() not in {head, target.get("id")}:
            _fail("当前 Git 提交与该操作不符，请检查后续升级")
    return head


def _git(home: Path, head: str, *, no_deps: bool, dry_run: bool) -> None:
    """Check out the retained source commit and optionally resync dependencies."""
    if dry_run:
        _say(f"将切换 Git HEAD：{head}")
        return
    result = subprocess.run(
        ["git", "-C", str(home), "checkout", "--detach", head],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        _fail(result.stderr.strip() or "Git 回滚失败")
    if not no_deps:
        uv = shutil.which("uv")
        if uv is None:
            _fail("找不到 uv，无法恢复锁定依赖")
        result = subprocess.run(
            [uv, "sync", "--locked", "--project", str(home)],
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            _fail(result.stderr.strip() or "依赖同步失败")
    _say(f"Git HEAD 已切回：{head}")


def _run(
    home: Path, identity: str, operation: dict[str, Any], args: argparse.Namespace
) -> None:
    """Resume the same offline recovery, fencing live startup until completion."""
    receipt = operation.get("rollback")
    if isinstance(receipt, dict) and receipt.get("status") == "completed":
        _say(f"操作 {identity} 已回滚。")
        return
    status = operation.get("status")
    if status == "succeeded" and not args.force and receipt is None:
        _fail("该更新已成功；如确需降级，请使用 --force")
    if status not in ROLLBACK_STATUSES:
        _fail(f"当前状态不能回滚：{status}")
    steps = _plan(home, operation, args, receipt)
    database = steps.database
    lease = _offline(
        home, database, read_frontend=operation.get("frontend") is not None
    )
    with nullcontext() if args.dry_run else lease:
        interface = _frontend_source(home, operation)
        if not args.dry_run:
            operation["rollback"] = steps.intent
            _save(home, identity, operation)
        if steps.backup is not None:
            _restore_database(steps.backup, database, dry_run=args.dry_run)
            if not args.dry_run:
                steps.intent["database_done"] = True
                _save(home, identity, operation)
        if interface is not None:
            _restore_frontend(*interface, dry_run=args.dry_run)
        _git(
            home,
            steps.source,
            no_deps=not steps.intent["sync_dependencies"],
            dry_run=args.dry_run,
        )
        if not args.dry_run:
            _complete(home, identity, operation, steps.intent)


def _plan(
    home: Path, operation: dict[str, Any], args: argparse.Namespace, receipt: object
) -> _Steps:
    """Bind the Git source and offline restore choices."""
    generation = home / "data/updates/generation"
    if generation.is_file() and generation.read_text().strip() != operation["id"]:
        _fail("已有后续升级接管当前部署，请核对其操作标识")
    source = _git_source(home, operation)
    backup = _backup(operation, args, receipt)
    database = _database(home, operation)
    sync_dependencies = (
        receipt["sync_dependencies"] if isinstance(receipt, dict) else not args.no_deps
    )
    intent = {
        "source": source,
        "restore_database": (
            receipt["restore_database"]
            if isinstance(receipt, dict)
            else backup is not None
        ),
        "sync_dependencies": sync_dependencies,
        "database_done": isinstance(receipt, dict)
        and receipt.get("database_done") is True,
        "status": "running",
    }
    return _Steps(source, database, backup, intent)


def _backup(
    operation: dict[str, Any], args: argparse.Namespace, receipt: object
) -> Path | None:
    """Select a backup using runtime evidence or an explicit restore flag."""
    if isinstance(receipt, dict):
        if receipt.get("database_done"):
            return None
        restore = receipt.get("restore_database") is True
    else:
        restore = not args.no_db and (
            args.restore_db
            or (
                operation.get("runtime_entered") is False
                and operation.get("application_ready") is not True
            )
        )
    path = operation.get("backup")
    if not isinstance(path, str):
        _say("操作记录没有 SQLite 备份，保留当前数据库。")
        return None
    if not restore:
        _say("保留当前数据库。")
        return None
    source = Path(path)
    if not source.is_file():
        _fail(f"SQLite 备份不存在：{source}")
    return source


def _restore_frontend(active: Path, source: str | None, *, dry_run: bool) -> None:
    """Return the frontend selection to the application version it shipped with."""
    if dry_run:
        _say(f"将恢复管理界面入口：{source or '本地构建'}")
    elif source is None:
        active.unlink(missing_ok=True)
    else:
        _atomic_file(active, content=source.encode())


def _complete(
    home: Path,
    identity: str,
    operation: dict[str, Any],
    intent: dict[str, Any],
) -> None:
    """Retain the Git recovery for workspace verification."""
    operation.update(
        status="interrupted", recovery="unverified", restart_required=False
    )
    operation["rollback"] = {**intent, "status": "completed"}
    _save(home, identity, operation)
    _say(f"操作 {identity} 已回滚；服务需要由你重新启动。")
    _say(f"启动命令：uv run apeiria --cwd {home} run")


def main(argv: list[str] | None = None) -> int:
    """Select one operation, roll back its deployment, then report how to start."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", type=Path, default=Path(), help="home root")
    parser.add_argument("--id", help="retained operation identity")
    parser.add_argument("--dry-run", action="store_true", help="print without mutating")
    database = parser.add_mutually_exclusive_group()
    database.add_argument(
        "--restore-db",
        action="store_true",
        help="restore the backup even after the new instance served",
    )
    database.add_argument("--no-db", action="store_true", help="skip database restore")
    parser.add_argument("--no-deps", action="store_true", help="skip uv sync for Git")
    parser.add_argument(
        "--force", action="store_true", help="allow rollback of a succeeded operation"
    )
    args = parser.parse_args(argv)
    home = args.cwd.resolve()
    lock = _exclusive(home / "data/updates/writer.lock")
    try:
        with nullcontext() if args.dry_run else lock:
            identity, operation = _operation(home, args.id)
            _run(home, identity, operation, args)
    except OSError as exc:
        _fail(f"回滚写入或读取失败，请核对原操作：{exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
