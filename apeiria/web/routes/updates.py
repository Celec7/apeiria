"""Expose Git preview and update handoff through the management API."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from apeiria.journal import Entry
from apeiria.updates.records import tokens
from apeiria.updates.records.model import Channel, UpdateRecord
from apeiria.updates.records.status import TOKEN_HEADER, progress_payload
from apeiria.updates.types import Catalog, Reference, Snapshot, UpdateError
from apeiria.web.deps import RestartDep, UpdateEngineDep
from apeiria.web.routes.auth import administrator
from apeiria.web.routes.common import MAX_CURSOR

router = APIRouter(prefix="/updates", dependencies=[Depends(administrator)])
progress_router = APIRouter(prefix="/updates")


class PreviewRequest(BaseModel):
    """Select one channel and target for candidate preparation."""

    model_config = ConfigDict(extra="forbid")
    target: str = Field(min_length=1, max_length=1024)
    channel: Channel = "stable"


class ReleaseCheckRequest(BaseModel):
    """Refresh the stable channel's GitHub release catalog."""

    model_config = ConfigDict(extra="forbid")
    remote: str = Field(default="origin", min_length=1, max_length=1024)
    include_prerelease: bool = False


class ApplyRequest(BaseModel):
    """Bind the confirmed update to the instance observed by the administrator."""

    model_config = ConfigDict(extra="forbid")
    instance_id: str = Field(pattern=r"^[0-9a-f]{32}$")


def _view(record: UpdateRecord) -> dict[str, Any]:
    """Expose the record without its status-token digest."""
    return record.model_dump(mode="json", exclude={"token_hash"})


@router.get("/status")
async def status(engine: UpdateEngineDep) -> Snapshot:
    """Read the current exact checkout without changing source files."""
    try:
        return await engine.status()
    except (UpdateError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/refs")
async def refs(engine: UpdateEngineDep) -> tuple[Reference, ...]:
    """List known branches, remotes and tags without fetching."""
    try:
        return await engine.refs()
    except (UpdateError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/releases")
async def releases(
    engine: UpdateEngineDep,
    *,
    remote: Annotated[str, Query(min_length=1, max_length=1024)] = "origin",
    include_prerelease: bool = False,
) -> Catalog:
    """Read cached GitHub release metadata for the stable channel."""
    try:
        return await engine.releases(remote, include_prerelease=include_prerelease)
    except (UpdateError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/releases/check")
async def check_releases(body: ReleaseCheckRequest, engine: UpdateEngineDep) -> Catalog:
    """Refresh GitHub release metadata explicitly."""
    try:
        return await engine.check_releases(
            body.remote, include_prerelease=body.include_prerelease
        )
    except (UpdateError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/preview", status_code=201)
async def preview(body: PreviewRequest, engine: UpdateEngineDep) -> dict[str, Any]:
    """Prepare a candidate and return the one-session status token to the browser."""
    try:
        record, token = await engine.preview(body.target, body.channel)
    except (UpdateError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"record": _view(record), "token": token}


@router.get("/{identity}")
async def get(identity: str, engine: UpdateEngineDep) -> dict[str, Any]:
    """Read one retained update record without exposing its token digest."""
    try:
        return _view(engine.get(identity))
    except (UpdateError, ValueError, OSError) as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/{identity}/logs")
async def logs(
    identity: str,
    engine: UpdateEngineDep,
    after: Annotated[int, Query(ge=0, le=MAX_CURSOR)] = 0,
) -> tuple[Entry, ...]:
    """Read one bounded page of retained update progress."""
    try:
        return engine.logs(identity, after=after)
    except (UpdateError, ValueError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{identity}/apply", status_code=202)
async def apply(
    identity: str,
    body: ApplyRequest,
    engine: UpdateEngineDep,
    restart: RestartDep,
) -> dict[str, Any]:
    """Hand one prepared update to the detached updater and stop this instance."""
    if body.instance_id != restart.instance_id:
        raise HTTPException(409, "实例已经变化，请重新预览后再决定是否更新")
    if not restart.managed or restart.requested:
        raise HTTPException(409, "当前实例不能接纳更新后重启，请通过 apeiria run 启动")
    if engine.busy:
        raise HTTPException(409, "更新正在执行，请等待完成")
    try:
        record = await engine.apply(identity, restart)
    except (UpdateError, OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return _view(record)


@progress_router.get("/progress/{identity}")
async def progress(
    identity: str,
    engine: UpdateEngineDep,
    token: Annotated[str | None, Header(alias=TOKEN_HEADER)] = None,
) -> Response:
    """Authorize the one update-session token while the application restarts."""
    try:
        record = engine.get(identity)
    except (UpdateError, ValueError, OSError) as exc:
        raise HTTPException(404, "更新记录不存在") from exc
    if not tokens.matches(token, record.token_hash, expires_at=record.token_expires_at):
        raise HTTPException(401, "更新状态 token 无效或已过期")
    try:
        body = progress_payload(engine.root, identity)
    except (ValueError, OSError) as exc:
        raise HTTPException(503, "更新状态暂不可用") from exc
    return Response(body, media_type="application/json")
