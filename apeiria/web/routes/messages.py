"""Expose authenticated message history and resumable SSE."""

from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from apeiria.messaging import (
    MAX_PAGE_SIZE,
    Channel,
    ChannelKind,
    Content,
    IdentityProfile,
    Message,
    MessageDraft,
    MessageError,
    MessageRef,
    Observation,
    Origin,
    Outbound,
    OutboundText,
    Recall,
    project,
)
from apeiria.messaging.attachments import (
    Attachment,
    AttachmentError,
    AttachmentUnavailableError,
)
from apeiria.web.deps import AttachmentsDep, MessagesDep, SenderDep, chat
from apeiria.web.routes.auth import administrator
from apeiria.web.routes.common import (
    MAX_CURSOR,
    parse_cursor,
    session_probe,
)
from apeiria.web.sse import Event, EventStream, encode

router = APIRouter(prefix="/messages", dependencies=[Depends(administrator)])
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[int, Query(ge=0, le=MAX_CURSOR)]


class MessageView(Message):
    """Include read-only content traits without adding another persisted body."""

    content: Content


class ChannelView(Channel):
    """Include optional external profile fields and WebChat archive state."""

    display_name: str | None = None
    avatar_url: str | None = None
    archived: bool | None = None


async def _channel_views(
    request: Request, messages: MessagesDep, values: tuple[Channel, ...]
) -> tuple[ChannelView, ...]:
    """Load profile and WebChat presentation fields in one owner lookup each."""
    webchat_ids = tuple(value.id for value in values if value.platform == "webchat")
    conversations = (
        {
            item.channel_id: item
            for item in await chat(request).from_channels(webchat_ids)
        }
        if webchat_ids
        else {}
    )
    profiles = await messages.channel_profiles(tuple(value.id for value in values))
    views: list[ChannelView] = []
    for value in values:
        conversation = conversations.get(value.id)
        profile = profiles.get(value.id)
        extra: dict[str, object] = {}
        if conversation is not None:
            extra["display_name"] = conversation.name
            extra["archived"] = conversation.archived
        elif profile is not None and profile.display_name:
            extra["display_name"] = profile.display_name
        if profile is not None and profile.avatar_url:
            extra["avatar_url"] = profile.avatar_url
        views.append(ChannelView(**value.model_dump(), **extra))
    return tuple(views)


def _view(message: Message, profile: IdentityProfile | None = None) -> MessageView:
    """Present durable facts, filling only missing sender presentation fields."""
    values = message.model_dump()
    if profile is not None:
        values["sender_name"] = message.sender_name or profile.display_name
        values["sender_avatar"] = message.sender_avatar or profile.avatar_url
    return MessageView(**values, content=project(message))


async def _views(
    messages: MessagesDep, values: tuple[Message, ...]
) -> tuple[MessageView, ...]:
    """Read identity fallbacks once for a page of messages."""
    keys = tuple(
        {
            (value.channel.platform, value.channel.bot, value.sender)
            for value in values
            if not value.sender_name or not value.sender_avatar
        }
    )
    profiles = await messages.identity_profiles(keys) if keys else {}
    return tuple(
        _view(
            value,
            profiles.get((value.channel.platform, value.channel.bot, value.sender)),
        )
        for value in values
    )


@router.get("/{message_id}/observations")
async def observations(
    message_id: Annotated[int, Path(ge=1, le=MAX_CURSOR)], messages: MessagesDep
) -> tuple[Observation, ...]:
    """Read raw observations explicitly under the same administrator permission."""
    if await messages.get(message_id) is None:
        raise HTTPException(404, "消息不存在")
    return await messages.observations(message_id)


class AttachmentRequest(BaseModel):
    """Identify one persisted message part without accepting a client-provided URL."""

    model_config = ConfigDict(extra="forbid")
    path: tuple[Annotated[int, Field(ge=0, le=4095)], ...] = Field(
        min_length=1, max_length=8
    )


class NativeSend(BaseModel):
    """Submit one administrator text send to a native conversation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: UUID = Field(default_factory=uuid4)
    text: str = Field(min_length=1, max_length=65536)
    reply_to: Annotated[int, Field(ge=1, le=MAX_CURSOR)] | None = None


@router.post("/{message_id}/attachments")
async def fetch_attachment(
    message_id: Annotated[int, Path(ge=1, le=MAX_CURSOR)],
    body: AttachmentRequest,
    messages: MessagesDep,
    attachments: AttachmentsDep,
) -> Attachment:
    """Explicitly obtain a stored platform reference or reuse its unexpired cache."""
    message = await messages.get(message_id)
    if message is None:
        raise HTTPException(404, "消息不存在")
    try:
        return await attachments.obtain(message.id, body.path)
    except AttachmentError as exc:
        raise HTTPException(400, str(exc)) from exc
    except AttachmentUnavailableError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/channels", response_model_exclude_unset=True)
async def channels(  # noqa: PLR0913 - Each optional filter is an HTTP query parameter.
    messages: MessagesDep,
    request: Request,
    *,
    platform: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    bot: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    kind: ChannelKind | None = None,
    target: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
    parent: Annotated[str | None, Query(max_length=512)] = None,
    after: Cursor = 0,
    limit: Limit = 100,
) -> tuple[ChannelView, ...]:
    """List conversations without exposing platform objects or write operations."""
    values = await messages.channels(
        platform,
        bot=bot,
        kind=kind,
        target=target,
        parent=parent,
        after=after,
        limit=limit,
    )
    return await _channel_views(request, messages, values)


@router.get("/channels/{channel_id}", response_model_exclude_unset=True)
async def channel(
    channel_id: Annotated[int, Path(ge=1, le=MAX_CURSOR)],
    messages: MessagesDep,
    request: Request,
) -> ChannelView:
    """Read an exact stored address independently of directory filters and pages."""
    value = await messages.get_channel(channel_id)
    if value is None:
        raise HTTPException(404, "会话不存在")
    return (await _channel_views(request, messages, (value,)))[0]


@router.post("/channels/{channel_id}/send")
async def send_native(
    channel_id: Annotated[int, Path(ge=1, le=MAX_CURSOR)],
    body: NativeSend,
    messages: MessagesDep,
    sender: SenderDep,
) -> Outbound:
    """Send one administrator text through the native outbound owner.

    The sender owns platform capability checks, Alconna export, adapter delivery
    and durable message linkage. This route only resolves the channel and reply
    target, and records the administrator operation as a system origin.
    """
    channel = await messages.get_channel(channel_id)
    if channel is None:
        raise HTTPException(404, "会话不存在")
    if channel.platform == "webchat":
        raise HTTPException(400, "WebChat 会话请使用 WebChat 发送接口")
    reply = None
    if body.reply_to is not None:
        target = await messages.get(body.reply_to)
        if target is None or target.channel_id != channel_id:
            raise HTTPException(400, "引用消息不在当前会话")
        reply = MessageRef(id=target.id, channel_id=target.channel_id, seq=target.seq)
    draft = MessageDraft(
        content=(OutboundText(type="text", text=body.text),),
        reply_to=reply,
    )
    return await sender(
        channel,
        draft,
        Origin(kind="system", ref=f"web:{body.request_id}"),
    )


@router.get("/lookup")
async def lookup(
    messages: MessagesDep,
    channel_id: Annotated[int, Query(ge=1, le=MAX_CURSOR)],
    ids: Annotated[
        list[Annotated[int, Query(ge=1, le=MAX_CURSOR)]],
        Query(max_length=MAX_PAGE_SIZE),
    ],
) -> tuple[MessageView, ...]:
    """Read selected messages only from their explicitly requested conversation."""
    return await _views(messages, await messages.lookup(channel_id, tuple(ids)))


@router.get("/history")
async def history(
    messages: MessagesDep,
    *,
    channel_id: Annotated[int | None, Query(ge=1, le=MAX_CURSOR)] = None,
    after: Annotated[int | None, Query(ge=0, le=MAX_CURSOR)] = None,
    before: Annotated[int | None, Query(ge=0, le=MAX_CURSOR)] = None,
    limit: Limit = 100,
    query: Annotated[str | None, Query(max_length=256)] = None,
) -> tuple[MessageView, ...]:
    """Read the recent page, forward cursor pages, or literal text matches."""
    try:
        values = await messages.history(
            channel_id, after=after, before=before, limit=limit, query=query
        )
        return await _views(messages, values)
    except MessageError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/updates/stream")
async def updates(
    request: Request,
    messages: MessagesDep,
    channel_id: Annotated[int, Query(ge=1, le=MAX_CURSOR)],
    after: Cursor = 0,
    recall_after: Cursor = 0,
) -> EventStream:
    """Stream message and recall facts using independently resumable cursors."""
    cursor = request.headers.get("last-event-id")
    if cursor is not None:
        after, recall_after = _update_cursor(cursor)
    if await messages.get_channel(channel_id) is None:
        raise HTTPException(404, "会话不存在")
    if after > await messages.cursor() or recall_after > await messages.recall_cursor():
        raise HTTPException(409, "更新游标超出当前记录，请重新读取历史")

    authenticated = session_probe(request)

    async def events() -> AsyncGenerator[Event]:
        """Advance only the fact cursor represented by each emitted event."""
        message_cursor, recall_cursor = after, recall_after
        try:
            async with aclosing(
                messages.follow_updates(
                    channel_id, after=after, recall_after=recall_after
                )
            ) as values:
                async for value in values:
                    if isinstance(value, Recall):
                        recall_cursor = value.id
                        yield Event(
                            "recall",
                            value.model_dump(mode="json"),
                            f"{message_cursor}:{recall_cursor}",
                        )
                    else:
                        message_cursor = value.id
                        view = (await _views(messages, (value,)))[0]
                        yield Event(
                            "message",
                            view.model_dump(mode="json"),
                            f"{message_cursor}:{recall_cursor}",
                        )
        except SQLAlchemyError:
            logger.exception("Message update stream unavailable")
            yield Event("error", {"detail": "消息更新暂时不可用，请稍后重新连接"})

    return EventStream(encode(events(), authenticated=authenticated))


def _update_cursor(value: str) -> tuple[int, int]:
    """Decode both fact cursors without confusing recall IDs with message IDs."""
    message, separator, recall = value.partition(":")
    if not separator:
        raise HTTPException(400, "更新游标无效")
    return _cursor(message), _cursor(recall)


def _cursor(value: str) -> int:
    """Parse a Last-Event-ID within the database's signed integer range."""
    return parse_cursor(value, maximum=MAX_CURSOR, error="消息游标无效")
