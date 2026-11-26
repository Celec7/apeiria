"""Expose bounded memory administration to authenticated operators."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from apeiria.memory import MemoryOperationError, MemoryPage
from apeiria.web.deps import MemoriesDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/memories", dependencies=[Depends(administrator)])


@router.get("")
async def list_memories(
    memories: MemoriesDep,
    after: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MemoryPage:
    """Read one stable page of present memories and their minimal evidence."""
    try:
        return await memories.administration_list(after=after, limit=limit)
    except MemoryOperationError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/{identity}", status_code=204)
async def erase_memory(identity: str, memories: MemoriesDep) -> None:
    """Erase one item under administrator authority and retain its locks."""
    receipt = await memories.administration_erase(identity)
    if receipt.status == "no_hit":
        raise HTTPException(404, "记忆不存在或已被擦除")
    if receipt.status == "rejected":
        raise HTTPException(409, receipt.reason)
