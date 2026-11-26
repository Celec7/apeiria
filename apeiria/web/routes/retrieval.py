"""Expose explicit, bounded retrieval index administration."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from apeiria.messaging import Channel
from apeiria.models import ModelError
from apeiria.retrieval import EmbeddingIndexStatus, IndexProgress
from apeiria.web.deps import MessagesDep, RetrievalDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/retrieval", dependencies=[Depends(administrator)])


class ChannelPage(BaseModel):
    """Return one finite page of stored conversations to administrators."""

    model_config = ConfigDict(extra="forbid")

    items: tuple[Channel, ...]
    next_after: int | None = Field(default=None, ge=1)


class IndexPage(BaseModel):
    """Report one keyword and vector indexing step without hiding partial progress."""

    model_config = ConfigDict(extra="forbid")

    keyword: IndexProgress
    vectors_indexed: int = Field(ge=0)
    embedding: EmbeddingIndexStatus


@router.get("/channels")
async def list_channels(
    messages: MessagesDep,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ChannelPage:
    """Read stored channel identities without scanning message bodies."""
    items = await messages.channels(after=after, limit=limit)
    next_after = items[-1].id if len(items) == limit else None
    return ChannelPage(items=items, next_after=next_after)


@router.get("/channels/{channel_id}/index")
async def index_status(
    channel_id: Annotated[int, Path(ge=1)],
    messages: MessagesDep,
    retrieval: RetrievalDep,
) -> EmbeddingIndexStatus:
    """Read finite keyword and embedding coverage for one persisted channel."""
    if await messages.get_channel(channel_id) is None:
        raise HTTPException(404, "频道不存在")
    try:
        return await retrieval.embedding_index_status(channel_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/channels/{channel_id}/index")
async def index_next_page(
    channel_id: Annotated[int, Path(ge=1)],
    messages: MessagesDep,
    retrieval: RetrievalDep,
    limit: Annotated[int, Query(ge=1, le=32)] = 32,
) -> IndexPage:
    """Advance keyword history and explicitly prepare one vector page."""
    if await messages.get_channel(channel_id) is None:
        raise HTTPException(404, "频道不存在")
    try:
        keyword = await retrieval.sync(channel_id)
        vectors_indexed = await retrieval.index_embeddings(channel_id, limit=limit)
        embedding = await retrieval.embedding_index_status(channel_id)
    except ModelError as exc:
        raise HTTPException(503, "Embedding 当前不可用，关键词检索仍可使用") from exc
    except (ImportError, OSError) as exc:
        raise HTTPException(503, "sqlite-vec 或本地 Embedding 依赖不可用") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "向量索引暂不可用，请检查检索扩展与数据库") from exc
    return IndexPage(
        keyword=keyword,
        vectors_indexed=vectors_indexed,
        embedding=embedding,
    )
