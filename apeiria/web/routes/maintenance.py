"""Expose concise extension maintenance attention without database internals."""

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict

from apeiria.web.deps import JobsDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/maintenance", dependencies=[Depends(administrator)])
OwnerName = Literal["extensions"]


class OwnerAttention(BaseModel):
    """Report whether the extension owner has items that need attention."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    owner: OwnerName
    status: Literal["clear", "attention", "unknown"]
    count: int | None


@router.get("/attention")
async def attention(jobs: JobsDep) -> tuple[OwnerAttention, ...]:
    """Summarize extension attention without exposing task identities."""
    try:
        value = await asyncio.to_thread(jobs.attention)
    except Exception as exc:  # noqa: BLE001 - report unknown owner state.
        logger.opt(exception=exc).warning("Extension attention unavailable")
        return (OwnerAttention(owner="extensions", status="unknown", count=None),)
    count = len(value)
    return (
        OwnerAttention(
            owner="extensions",
            status="attention" if count else "clear",
            count=count,
        ),
    )
