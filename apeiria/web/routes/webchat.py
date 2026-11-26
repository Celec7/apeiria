"""Expose conversations and durable input through authenticated HTTP routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from apeiria.messaging import MAX_CURSOR, MAX_PAGE_SIZE, MessageConflictError
from apeiria.web.deps import ChatDep
from apeiria.web.routes.auth import administrator
from apeiria.webchat import (
    ChatError,
    ChatUnavailableError,
    Conversation,
    Dispatch,
    NewConversation,
    Rename,
    Send,
    Sent,
)

router = APIRouter(prefix="/webchat", dependencies=[Depends(administrator)])
MessageId = Annotated[int, Query(ge=1, le=MAX_CURSOR)]


@router.get("/dispatches")
async def dispatches(
    chat: ChatDep,
    message_ids: Annotated[list[MessageId], Query(max_length=MAX_PAGE_SIZE)],
) -> tuple[Dispatch, ...]:
    """Read claimed outcomes for the currently visible debug input messages."""
    return await chat.dispatches(tuple(message_ids))


Identity = Annotated[
    str, Path(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
]


@router.get("/conversations")
async def conversations(
    chat: ChatDep,
    *,
    after: Annotated[str, Query(max_length=128)] = "",
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 100,
    archived: bool = False,
    query: Annotated[str, Query(max_length=128)] = "",
) -> tuple[Conversation, ...]:
    """List actual conversations without simulated users or membership queries."""
    return await chat.conversations(
        after=after, limit=limit, archived=archived, query=query
    )


@router.post("/conversations", status_code=201)
async def create(body: NewConversation, chat: ChatDep) -> Conversation:
    """Create one immutable private or group destination for native messages."""
    try:
        return await chat.create(body)
    except ChatError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: Identity, chat: ChatDep) -> Conversation:
    """Read current or archived metadata without changing its state."""
    value = await chat.get(conversation_id)
    if value is None:
        raise HTTPException(404, "对话不存在")
    return value


@router.put("/conversations/{conversation_id}")
async def rename(
    conversation_id: Identity, body: Rename, chat: ChatDep
) -> Conversation:
    """Change the title without permitting a mode or routing identity change."""
    try:
        return await chat.rename(conversation_id, body.name)
    except ChatError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/conversations/{conversation_id}")
async def archive(conversation_id: Identity, chat: ChatDep) -> Conversation:
    """Archive new input while retaining message history and accepted effects."""
    return await _archive(chat, conversation_id, archived=True)


@router.post("/conversations/{conversation_id}/restore")
async def restore(conversation_id: Identity, chat: ChatDep) -> Conversation:
    """Restore the original conversation without replaying its history."""
    return await _archive(chat, conversation_id, archived=False)


async def _archive(chat: ChatDep, identity: str, *, archived: bool) -> Conversation:
    """Translate expected metadata errors without interpreting database failures."""
    try:
        return await chat.set_archived(identity, archived=archived)
    except ChatError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/send", status_code=202)
async def send(body: Send, chat: ChatDep) -> Sent:
    """Accept input once without tying native processing to an HTTP connection."""
    try:
        return await chat.send(body)
    except MessageConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ChatError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ChatUnavailableError as exc:
        raise HTTPException(503, str(exc)) from exc
