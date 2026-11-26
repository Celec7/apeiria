"""Exclude schema changes while cooperating database users remain active."""

import fcntl
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path


class DatabaseError(ValueError):
    """Report an absent, uninitialized, or incompatible database."""


class DatabaseBusyError(DatabaseError):
    """Reject access that conflicts with a live database or schema operation."""


@contextmanager
def lease(
    path: Path,
    *,
    exclusive: bool = False,
    create: bool = False,
    suffix: str = ".lock",
) -> Generator[None]:
    """Hold a nonblocking sibling lock without opening an extra SQLite file handle.

    Existing lock files can be read-only. Creation is allowed for explicit
    initialization or a missing coordination file beside an existing database.
    """
    path = path.resolve()
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        message = "数据库不存在，请先运行 apeiria init"
        raise DatabaseError(message)
    if exclusive and path.is_file() and path.stat().st_nlink > 1:
        message = (
            "数据库存在硬链接别名，无法确认离线范围；请保留文件并先核对所有访问进程"
        )
        raise DatabaseError(message)
    lock = path.with_name(path.name + suffix)
    try:
        handle = lock.open("rb")
    except FileNotFoundError:
        handle = lock.open("a+b")
    with handle:
        try:
            fcntl.flock(
                handle, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
            )
        except BlockingIOError as exc:
            message = (
                "数据库正在使用或执行 schema 操作；请停止相关应用并等待维护完成后再试"
            )
            raise DatabaseBusyError(message) from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
