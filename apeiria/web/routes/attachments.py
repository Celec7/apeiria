"""Expose authenticated uploads, live listings and content reads."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from nonebot.log import logger

from apeiria.messaging.attachments import Attachment, AttachmentError, AttachmentPage
from apeiria.web.deps import AttachmentsDep
from apeiria.web.files import FileResponse
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/attachments", dependencies=[Depends(administrator)])
Identity = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


@router.get("")
async def listing(
    attachments: AttachmentsDep,
    after: Annotated[str, Query(max_length=32)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    source: Literal["upload", "cache"] | None = None,
) -> AttachmentPage:
    """Read one page of live attachment references without fetching content."""
    try:
        return await attachments.list(after=after, limit=limit, source=source)
    except AttachmentError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("", status_code=201)
async def upload(
    request: Request,
    attachments: AttachmentsDep,
    name: Annotated[str, Query(min_length=1, max_length=255)],
) -> Attachment:
    """Store a bounded raw request stream without buffering or multipart parsing."""
    try:
        return await attachments.stage(request.stream(), name)
    except AttachmentError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        logger.exception("Attachment upload storage unavailable")
        raise HTTPException(503, "附件存储暂时不可用，请检查应用日志") from exc


@router.get("/{identity}")
async def metadata(identity: Identity, attachments: AttachmentsDep) -> Attachment:
    """Read available metadata without downloading or fetching file content."""
    try:
        return await attachments.read(identity)
    except AttachmentError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/{identity}/content")
async def content(identity: Identity, attachments: AttachmentsDep) -> FileResponse:
    """Stream an opened attachment under the same administrator authentication."""
    try:
        value = await attachments.read(identity)
        opened = attachments.open(identity)
        content = await opened.__aenter__()
    except AttachmentError as exc:
        raise HTTPException(404, str(exc)) from exc
    except OSError as exc:
        logger.exception("Attachment content storage unavailable")
        raise HTTPException(503, "附件存储暂时不可用，请检查应用日志") from exc
    try:
        return FileResponse(
            content,
            name=value.name,
            size=value.size,
            media_type=value.media_type,
            inline=value.media_type.startswith("image/"),
        )
    except BaseException:
        await opened.__aexit__(None, None, None)
        raise
