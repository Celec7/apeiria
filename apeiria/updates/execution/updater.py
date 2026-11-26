"""Run one update after the old process exits, including automatic rollback."""

import argparse
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from nonebot.log import logger

from apeiria import config
from apeiria.files import locked
from apeiria.updates.execution import apply
from apeiria.updates.records import history
from apeiria.updates.records.status import StatusServer
from apeiria.updates.types import UpdateError

HEALTH_TIMEOUT = 120
EXIT_TIMEOUT = 90
HEALTH_INTERVAL = 0.5
HTTP_OK = 200


async def _wait_for_exit(pid: int) -> None:
    """Wait until the old application process is gone before touching its source."""
    if pid <= 0:
        return
    deadline = time.monotonic() + EXIT_TIMEOUT
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError as exc:
            raise UpdateError("无法确认旧应用是否退出，已停止更新") from exc
        await asyncio.sleep(0.1)
    raise UpdateError("旧应用未在时限内退出，已停止更新")


def _address(root: Path) -> tuple[str, int]:
    """Read the public management address that the updater temporarily owns."""
    settings = config.load(root / "data/config.yaml").config.nonebot
    host = settings.get("host", "127.0.0.1")
    port = settings.get("port", 8080)
    if not isinstance(host, str) or not isinstance(port, int):
        raise UpdateError("应用管理地址无效，无法启动更新状态页")
    return host, port


def _start_app(root: Path, identity: str) -> subprocess.Popen[bytes]:
    """Start the target application as an independent successor process."""
    log = history.directory(root, identity) / "app.log"
    environment = os.environ.copy()
    environment["APEIRIA_UPDATE_ID"] = identity
    with log.open("ab") as stream:
        return subprocess.Popen(
            [sys.executable, "-m", "apeiria", "--cwd", str(root), "run"],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


async def _healthy(process: subprocess.Popen[bytes], host: str, port: int) -> bool:
    """Poll the successor's health endpoint without treating an exit as success."""
    probe = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    deadline = time.monotonic() + HEALTH_TIMEOUT
    async with httpx.AsyncClient(timeout=2) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                return False
            try:
                response = await client.get(f"http://{probe}:{port}/healthz")
            except httpx.HTTPError:
                await asyncio.sleep(HEALTH_INTERVAL)
                continue
            if response.status_code == HTTP_OK:
                return True
            await asyncio.sleep(HEALTH_INTERVAL)
    return False


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Stop the successor process group after an unsuccessful verification."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)


async def _run(root: Path, identity: str, pid: int) -> None:
    """Own the update lock from handoff through commit or rollback."""
    await _wait_for_exit(pid)
    with locked(root / history.ROOT / "writer") as descriptor:
        record = history.read(root, identity)
        if record.phase != "prepared":
            raise UpdateError("更新记录不处于可执行状态")
        host, port = _address(root)
        server = StatusServer(
            root,
            identity,
            token_hash=record.token_hash,
            expires_at=record.token_expires_at,
            host=host,
            port=port,
        )
        try:
            try:
                server.start()
            except OSError:
                logger.exception("Update status server could not bind the public port")
            record = await apply.snapshot(root, record)
            record = await apply.install(root, record, descriptor)
            server.stop()
            process = _start_app(root, identity)
            if not await _healthy(process, host, port):
                _stop(process)
                record = await apply.rollback(
                    root, record, descriptor, restore_database=True
                )
                _start_app(root, identity)
                history.clear_current(root)
                history.append(root, identity, "更新失败，已回滚")
                return
            history.update(root, record, phase="committed")
            history.clear_current(root)
            history.append(root, identity, "更新完成")
        except BaseException as exc:
            logger.opt(exception=exc).error("Update did not commit")
            try:
                record = history.read(root, identity)
                if record.phase in {"applying", "verifying"}:
                    await apply.rollback(
                        root, record, descriptor, restore_database=True
                    )
                    _start_app(root, identity)
            except BaseException:
                logger.exception("Update rollback did not complete")
                try:
                    current = history.read(root, identity)
                    history.update(
                        root,
                        current,
                        phase="failed",
                        error="更新和回滚均未完成，请人工核对",
                    )
                except ValueError, OSError:
                    pass
                raise
            history.clear_current(root)
            if not isinstance(exc, (KeyboardInterrupt, SystemExit)):
                return
            raise
        finally:
            server.stop()


def main(argv: list[str] | None = None) -> None:
    """Parse the detached entry point and execute one retained update."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--id", required=True)
    parser.add_argument("--pid", required=True, type=int)
    arguments = parser.parse_args(argv)
    try:
        asyncio.run(_run(arguments.root.resolve(), arguments.id, arguments.pid))
    except Exception:  # noqa: BLE001 - detached entry reports its own failure.
        logger.exception("Detached update process failed")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
