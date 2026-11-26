"""Return authenticated prerequisite observations independently of runtime status."""

import asyncio

from fastapi import APIRouter, Depends

from apeiria.diagnostics import Report, inspect
from apeiria.web.deps import RootDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/diagnostics", dependencies=[Depends(administrator)])


@router.get("")
async def report(root: RootDep) -> Report:
    """Run blocking file checks outside the event loop without mutating setup."""
    return await asyncio.to_thread(inspect, root)
