"""Expose authenticated superuser grant management and observed identities."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from apeiria import config
from apeiria.messaging import MessageError
from apeiria.superusers import management
from apeiria.superusers.claims import ClaimError
from apeiria.web.deps import ClaimsDep, MessagesDep, RootDep, SuperusersDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/superusers", dependencies=[Depends(administrator)])


class Change(BaseModel):
    """Bind one exact identity change to the configuration revision observed."""

    model_config = ConfigDict(extra="forbid")
    identity: str = Field(min_length=3, max_length=320)
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.get("")
def read(root: RootDep, applied: SuperusersDep) -> dict[str, object]:
    """Report saved grants separately from the currently applied snapshot."""
    try:
        saved = management.read(root / "data/config.yaml")
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "超级用户配置无法读取，请检查配置文件") from exc
    active = tuple(str(item) for item in applied.identities())
    return {
        "identities": saved.identities,
        "revision": saved.revision,
        "applied": saved.identities == active,
        "applied_identities": active,
    }


@router.put("")
def change(body: Change, root: RootDep, applied: SuperusersDep) -> dict[str, object]:
    """Persist then apply one exact grant, retaining conflict drafts at caller."""
    try:
        updated = applied.apply_change(
            root / "data/config.yaml",
            body.identity,
            "grant",
            expected_revision=body.expected_revision,
        )
    except config.ConfigConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "identities": updated.identities,
        "revision": updated.revision,
        "applied": True,
    }


@router.delete("")
def revoke(body: Change, root: RootDep, applied: SuperusersDep) -> dict[str, object]:
    """Persist then apply one exact revocation across live consumers."""
    try:
        updated = applied.apply_change(
            root / "data/config.yaml",
            body.identity,
            "revoke",
            expected_revision=body.expected_revision,
        )
    except config.ConfigConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "identities": updated.identities,
        "revision": updated.revision,
        "applied": True,
    }


@router.get("/subjects")
async def subjects(
    messages: MessagesDep,
    *,
    q: Annotated[str, Query(max_length=256)] = "",
    platform: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    bot: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    """Search local human identities as candidates without granting them."""
    try:
        result = await messages.subjects(
            q, kind="user", platform=platform, bot=bot, limit=limit
        )
    except MessageError as exc:
        raise HTTPException(400, str(exc)) from exc
    return result.model_dump()


@router.get("/claim")
def claim_status(claims: ClaimsDep) -> dict[str, object]:
    """Return token state and expiry without exposing the token verifier."""
    try:
        return claims.status().__dict__
    except ClaimError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/claim")
def generate_claim(claims: ClaimsDep) -> dict[str, object]:
    """Explicitly issue one token and return its cleartext only once."""
    try:
        issued = claims.generate()
    except (ClaimError, OSError) as exc:
        raise HTTPException(503, "认领口令未能生成，请重新读取状态") from exc
    return {"token": issued.token, "expires_at": issued.expires_at}


@router.delete("/claim")
def revoke_claim(claims: ClaimsDep) -> dict[str, object]:
    """Revoke an uncommitted claim token without removing its grant."""
    try:
        return claims.revoke().__dict__
    except (ClaimError, OSError) as exc:
        raise HTTPException(503, "认领口令撤销结果未确认，请重新读取状态") from exc
