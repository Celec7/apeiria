"""Mount authenticated management routes on the native NoneBot FastAPI app."""

import time
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING

import nonebot
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from apeiria import config
from apeiria.db import DatabaseError
from apeiria.extensions.environment.environment import Environment
from apeiria.frontend import LOCAL_BUILD
from apeiria.models import ModelSettings
from apeiria.restart import RunError
from apeiria.web.deps import (
    AppliedConfigDep,
    ConfigRevisionDep,
    DatabaseDep,
    ExtensionRevisionDep,
    ModelsDep,
    RestartDep,
    RootDep,
    UpdateEngineDep,
)
from apeiria.web.routes.access import router as access_router
from apeiria.web.routes.agent import router as agent_router
from apeiria.web.routes.attachments import router as attachment_router
from apeiria.web.routes.auth import administrator
from apeiria.web.routes.auth import router as auth_router
from apeiria.web.routes.configuration import router as config_router
from apeiria.web.routes.diagnostics import router as diagnostic_router
from apeiria.web.routes.extensions import router as extension_router
from apeiria.web.routes.logs import router as log_router
from apeiria.web.routes.maintenance import router as maintenance_router
from apeiria.web.routes.memories import router as memories_router
from apeiria.web.routes.messages import router as message_router
from apeiria.web.routes.models import router as models_router
from apeiria.web.routes.retrieval import router as retrieval_router
from apeiria.web.routes.superusers import router as superusers_router
from apeiria.web.routes.updates import progress_router as update_progress_router
from apeiria.web.routes.updates import router as update_router
from apeiria.web.routes.webchat import router as webchat_router
from apeiria.web.routes.webtools import router as webtools_router

if TYPE_CHECKING:
    from apeiria.assembly.state import AppState


class RestartRequest(BaseModel):
    """Bind an administrator's restart intent to one observed application instance."""

    model_config = ConfigDict(extra="forbid")
    instance_id: str = Field(pattern=r"^[0-9a-f]{32}$")


def mount(app: FastAPI, state: AppState) -> None:
    """Attach management middleware, routes and assets to the native application."""
    started_at = time.monotonic()
    app.add_middleware(ManagementMiddleware)
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.add_exception_handler(SQLAlchemyError, database_unavailable)
    router = APIRouter(prefix="/api")
    router.include_router(auth_router)
    router.include_router(access_router)
    router.include_router(superusers_router)
    router.include_router(agent_router)
    router.include_router(config_router)
    router.include_router(attachment_router)
    router.include_router(message_router)
    router.include_router(models_router)
    router.include_router(webtools_router)
    router.include_router(retrieval_router)
    router.include_router(memories_router)
    router.include_router(webchat_router)
    router.include_router(extension_router)
    router.include_router(update_router)
    router.include_router(update_progress_router)
    router.include_router(log_router)
    router.include_router(maintenance_router)
    router.include_router(diagnostic_router)

    @router.get("/status", dependencies=[Depends(administrator)])
    async def status(
        database: DatabaseDep,
        engine: UpdateEngineDep,
        restart: RestartDep,
        root: RootDep,
        extension_revision: ExtensionRevisionDep,
        applied: AppliedConfigDep,
        models: ModelsDep,
        revision: ConfigRevisionDep,
    ) -> dict[str, object]:
        """Return observable instance status without exposing configuration secrets."""
        async with database.gate.read() as connection:
            await connection.execute(text("SELECT 1"))
        bots = tuple(nonebot.get_bots().values())
        return {
            "version": version("apeiria_bot"),
            "uptime_seconds": int(time.monotonic() - started_at),
            "database": "connected",
            "bots": len(bots),
            "bot_connections": [
                {"adapter": bot.adapter.get_name(), "id": bot.self_id} for bot in bots
            ],
            "plugins": len(nonebot.get_loaded_plugins()),
            "instance_id": restart.instance_id,
            "restart_available": restart.managed,
            "restart_requested": restart.requested,
            "restart_required": restart_required(
                root,
                revision,
                extension_revision,
                applied_config=applied,
                models=models.settings_snapshot(),
            ),
            "updates_supported": engine.supported,
        }

    @router.post("/restart", status_code=202, dependencies=[Depends(administrator)])
    async def request_restart(
        body: RestartRequest, restart: RestartDep, engine: UpdateEngineDep
    ) -> dict[str, object]:
        """Request native shutdown once for the instance the administrator observed."""
        if body.instance_id != restart.instance_id:
            raise HTTPException(409, "实例已经变化，请刷新状态后再决定是否重启")
        if not restart.managed:
            raise HTTPException(409, "当前入口不负责进程替换，请通过 apeiria run 启动")
        if engine.busy:
            raise HTTPException(409, "应用更新正在执行，请等待操作结算后再决定是否重启")
        try:
            restart.request()
        except (RunError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"instance_id": restart.instance_id, "requested": True}

    _mount_health(app)
    app.include_router(router)
    mount_assets(app, state.root)


def _mount_health(app: FastAPI) -> None:
    """Expose database readiness without requiring an administrator session."""

    @app.get("/healthz", include_in_schema=False)
    @app.get("/readyz", include_in_schema=False)
    async def health(database: DatabaseDep) -> JSONResponse:
        """Report database readiness for native supervisors and browsers."""
        try:
            async with database.gate.read() as connection:
                await connection.execute(text("SELECT 1"))
        except DatabaseError, SQLAlchemyError:
            return JSONResponse(
                {"status": "unavailable"},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            {"status": "ok"},
            headers={"Cache-Control": "no-store"},
        )


def restart_required(
    root: Path,
    revision: str,
    extension_revision: str | None,
    *,
    applied_config: config.Config | None = None,
    models: ModelSettings | None = None,
) -> bool | None:
    """Report known saved changes without hiding status when files are unreadable."""
    required = False
    try:
        current = config.load(root / "data/config.yaml")
        if applied_config is not None:
            applied = applied_config
            if models is not None:
                apeiria = applied.apeiria.model_copy(update={"models": models})
                applied = applied.model_copy(update={"apeiria": apeiria})
            required = current.config != applied
        else:
            required = current.revision != revision
        if not required:
            required = Environment(root).revision() != extension_revision
    except config.ConfigError, OSError:
        return True if required else None
    else:
        return required


class ManagementMiddleware:
    """Protect management requests while preserving streaming and cancellation."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the native application without a body-forwarding task or queue."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Validate origins and add private-response headers at the ASGI boundary."""
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        request = Request(scope)

        async def protected_send(message: Message) -> None:
            """Preserve native backpressure while adding management headers."""
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.url.netloc}"
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and origin != expected
            and origin
        ):
            response = JSONResponse({"detail": "请求来源不匹配"}, status_code=403)
            await response(scope, receive, protected_send)
            return
        await self.app(scope, receive, protected_send)


async def invalid_request(request: Request, error: Exception) -> Response:
    """Keep management input errors private without changing native route handling."""
    if not isinstance(error, RequestValidationError):
        raise error
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "请求格式或字段值无效"}, status_code=422)
    return await request_validation_exception_handler(request, error)


async def database_unavailable(request: Request, error: Exception) -> Response:
    """Report database failures to management callers without exposing SQL data."""
    if not request.url.path.startswith("/api/"):
        raise error
    logger.opt(exception=error).error("Management database unavailable")
    return JSONResponse({"detail": "数据库暂时不可用，请检查应用日志"}, status_code=503)


def mount_assets(app: FastAPI, root: Path) -> None:
    """Serve the local build produced from the current source checkout."""
    del root
    dist = LOCAL_BUILD

    @app.get("/", include_in_schema=False)
    async def index() -> Response:
        """Serve the current local build or report that it has not been built."""
        if not (dist / "index.html").is_file():
            return JSONResponse(
                {"detail": "前端尚未构建，请运行 pnpm build"},
                status_code=503,
            )
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/assets/{name:path}", include_in_schema=False)
    async def local_asset(name: str) -> Response:
        """Serve local build assets without a fallback to management API paths."""
        base = (dist / "assets").resolve()
        path = (base / name).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise HTTPException(404, "前端文件不存在")
        return FileResponse(path)

    @app.get("/favicon.svg", include_in_schema=False)
    async def icon() -> Response:
        """Serve the local development icon."""
        path = dist / "favicon.svg"
        if not path.is_file():
            raise HTTPException(404, "前端文件不存在")
        return FileResponse(path)
