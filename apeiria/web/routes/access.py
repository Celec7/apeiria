"""Adapt authenticated plugin policy editing and decision explanations to HTTP."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from apeiria.access import (
    AccessConflictError,
    Context,
    Decision,
    Policy,
    Snapshot,
)
from apeiria.messaging import MessageError
from apeiria.messaging.subjects import Subjects
from apeiria.web.deps import AccessDep, MessagesDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/access", dependencies=[Depends(administrator)])


class Save(Policy):
    """Bind a complete policy draft to the revision the administrator read."""

    expected_revision: int = Field(ge=0)


class Preview(BaseModel):
    """Evaluate a specific native identity against current committed restrictions."""

    model_config = ConfigDict(extra="forbid")
    plugin: str = Field(min_length=1, max_length=256)
    context: Context


@router.get("")
async def read(access: AccessDep) -> Snapshot:
    """Return the current persistent policy without importing plugin modules."""
    return await access.snapshot()


@router.put("")
async def save(body: Save, access: AccessDep) -> Snapshot:
    """Persist an explicit draft without overwriting a concurrent change."""
    try:
        return await access.save(
            Policy(**body.model_dump(exclude={"expected_revision"})),
            expected_revision=body.expected_revision,
        )
    except AccessConflictError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/preview")
async def preview(body: Preview, access: AccessDep) -> Decision:
    """Explain Access only, without running native rules or plugin permissions."""
    return await access.decide(body.plugin, body.context)


@router.get("/subjects")
async def subjects(
    messages: MessagesDep,
    *,
    kind: Literal["user", "channel"],
    q: Annotated[str, Query(max_length=256)] = "",
    platform: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    bot: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Subjects:
    """Read administrator-only local candidates without changing access policy."""
    try:
        return await messages.subjects(
            q, kind=kind, platform=platform, bot=bot, limit=limit
        )
    except MessageError as exc:
        raise HTTPException(400, str(exc)) from exc
