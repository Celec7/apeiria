"""Start the management application without native adapters and verify health."""

import asyncio
import json
import os
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI
from nonebot.drivers import ASGIMixin
from nonebot.log import logger

from apeiria.extensions.activation.loader import PluginLoadError
from apeiria.files import write
from apeiria.lifecycle import settle
from apeiria.restart import Restart
from apeiria.updates import UpdateError
from apeiria.updates.types import PREFLIGHT_REPORT_ENV, PREFLIGHT_REPORT_PATH

HEALTH_PATH = "/healthz"
HTTP_OK = 200


async def verify_health(
    app: FastAPI, *, host: str = "127.0.0.1", seconds: float = 30
) -> None:
    """Serve one ASGI application on an ephemeral port and require health."""
    config = uvicorn.Config(
        app,
        host=host,
        port=0,
        lifespan="off",
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(seconds):
            while not server.started:
                if task.done():
                    await task
                    reason = "候选实例在健康检查前退出"
                    raise UpdateError(reason)
                await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(f"http://{host}:{port}{HEALTH_PATH}")
        if response.status_code != HTTP_OK:
            reason = f"候选实例健康检查返回 {response.status_code}，拒绝升级"
            raise UpdateError(reason)
    finally:
        server.should_exit = True
        try:
            await settle(task)
        except Exception:  # noqa: BLE001 - health failure remains the primary error.
            logger.exception("Candidate server did not stop cleanly")


def run(root: Path, *, host: str = "127.0.0.1") -> None:
    """Start a candidate management instance and verify its health endpoint."""
    try:
        asyncio.run(_run(root, host=host))
    except PluginLoadError as exc:
        _record_plugin_report(root, exc.failures)
        raise
    _record_plugin_report(root, ())


def _record_plugin_report(root: Path, failures: tuple[tuple[str, str], ...]) -> None:
    """Emit completion evidence only for the parent-owned isolated preflight."""
    if os.environ.get(PREFLIGHT_REPORT_ENV) != "1":
        return
    values = [{"module": module, "code": code} for module, code in failures]
    write(root / PREFLIGHT_REPORT_PATH, json.dumps(values).encode(), replace=True)


async def _run(root: Path, *, host: str) -> None:
    """Configure the application, verify health, and release its database."""
    from apeiria.app import configure

    driver = configure(root, restart=Restart(), require_loaded_plugins=True)
    if not isinstance(driver, ASGIMixin) or not isinstance(driver.server_app, FastAPI):
        reason = "候选实例需要 NoneBot FastAPI Driver"
        raise UpdateError(reason)
    app = driver.server_app
    state = app.state.runtime
    await state.database.open()
    try:
        await verify_health(app, host=host)
    finally:
        await state.database.close()
