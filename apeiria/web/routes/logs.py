"""Expose bounded operational history and finite retained log streams."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import ValidationError

from apeiria.logs import LogError, LogFilter, Page
from apeiria.web.deps import LogsDep
from apeiria.web.routes.auth import administrator
from apeiria.web.routes.common import session_probe
from apeiria.web.sse import Event, EventStream, encode

router = APIRouter(prefix="/logs", dependencies=[Depends(administrator)])


@router.get("")
async def history(
    owner: LogsDep,
    *,
    before: Annotated[str | None, Query(max_length=80)] = None,
    level: Annotated[int, Query(ge=0, le=100)] = 0,
    query: Annotated[str, Query(max_length=256)] = "",
    source: Annotated[str, Query(max_length=256)] = "",
    start: float | None = None,
    end: float | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> Page:
    """Return recent matching history plus a cursor for subsequent live reads."""
    try:
        filters = LogFilter(
            level=level, query=query, source=source, start=start, end=end
        )
        return await asyncio.to_thread(
            owner.history,
            before=before,
            filters=filters,
            limit=limit,
        )
    except ValidationError as exc:
        raise HTTPException(422, "日志筛选或时间范围无效") from exc
    except (LogError, OSError) as exc:
        raise HTTPException(
            409, "日志记录暂不可用或游标无效，请重新读取并检查终端"
        ) from exc


@router.get("/stream")
async def stream(
    owner: LogsDep,
    request: Request,
    *,
    after: Annotated[str, Query(max_length=80)],
    level: Annotated[int, Query(ge=0, le=100)] = 0,
    query: Annotated[str, Query(max_length=256)] = "",
    source: Annotated[str, Query(max_length=256)] = "",
    start: float | None = None,
    end: float | None = None,
) -> EventStream:
    """Follow retained files with explicit loss and capture-degradation events."""
    cursor = request.headers.get("last-event-id", after)
    try:
        filters = LogFilter(
            level=level, query=query, source=source, start=start, end=end
        )
        await asyncio.to_thread(
            owner.read,
            cursor,
            filters=filters,
        )
    except ValidationError as exc:
        raise HTTPException(422, "日志筛选或时间范围无效") from exc
    except (LogError, OSError) as exc:
        raise HTTPException(409, "日志游标无效或文件不可用，请重新读取历史") from exc

    authenticated = session_probe(request)

    async def events() -> AsyncGenerator[Event]:
        """Advance through retained records without a per-client queue."""
        try:
            async with aclosing(
                owner.follow(
                    cursor,
                    filters=filters,
                )
            ) as pages:
                async for page in pages:
                    if page.gap or page.error or page.failed_writes:
                        yield Event(
                            "gap",
                            {
                                "detail": page.error
                                or "部分日志已轮转或不可用，无法完整补读",
                                "failed_writes": page.failed_writes,
                            },
                        )
                    for entry in page.entries:
                        yield Event("log", entry.model_dump(mode="json"), entry.cursor)
                    if page.cursor:
                        yield Event("cursor", {}, page.cursor)
        except LogError, OSError:
            yield Event("error", {"detail": "日志暂不可用，请读取历史并检查终端"})

    return EventStream(encode(events(), authenticated=authenticated))
