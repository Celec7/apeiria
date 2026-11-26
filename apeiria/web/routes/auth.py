"""Expose login and session HTTP endpoints for the instance administrator."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from apeiria.admin import AuthError
from apeiria.web.auth import (
    SESSION_SECONDS,
    Auth,
    InvalidCredentialsError,
    LoginLimitError,
)
from apeiria.web.deps import AuthDep

COOKIE = "apeiria_session"
router = APIRouter(prefix="/auth")


class Login(BaseModel):
    """Validate a bounded administrator login request."""

    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=1024)


class PasswordChange(BaseModel):
    """Keep both submitted passwords out of model representations."""

    model_config = ConfigDict(extra="forbid")
    old_password: SecretStr = Field(min_length=1, max_length=1024)
    new_password: SecretStr = Field(min_length=8, max_length=1024)


async def administrator(auth: AuthDep, request: Request) -> str:
    """Require a live administrator session from this management application."""
    return await authenticate(auth, request)


async def authenticate(auth: Auth, request: Request) -> str:
    """Authenticate one request against the assembled administrator owner."""
    try:
        return await auth.authenticate(request.cookies.get(COOKIE))
    except InvalidCredentialsError as exc:
        raise HTTPException(401, str(exc)) from exc
    except (AuthError, OSError) as exc:
        logger.error("Administrator credentials unavailable: {}", exc)
        raise HTTPException(503, "管理员凭据不可用，请通过命令行重新设置") from exc


@router.post("/password", dependencies=[Depends(administrator)])
async def change_password(
    body: PasswordChange,
    request: Request,
    response: Response,
    auth: AuthDep,
) -> dict[str, bool]:
    """Invalidate every prior session after a confirmed old-password change."""
    try:
        await auth.change_password(
            request.cookies.get(COOKIE),
            body.old_password.get_secret_value(),
            body.new_password.get_secret_value(),
            request.client.host if request.client else "unknown",
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(401, str(exc)) from exc
    except LoginLimitError as exc:
        raise HTTPException(429, str(exc), headers={"Retry-After": "60"}) from exc
    except AuthError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        logger.error("Administrator password change result unconfirmed: {}", exc)
        raise HTTPException(503, "密码修改结果未确认，请重新登录核对") from exc
    response.delete_cookie(COOKIE, path="/api")
    return {"changed": True}


@router.post("/login")
async def login(
    body: Login, request: Request, response: Response, auth: AuthDep
) -> dict[str, str]:
    """Create a durable session using a private same-site cookie."""
    try:
        token = await auth.login(
            body.username,
            body.password.get_secret_value(),
            request.client.host if request.client else "unknown",
        )
    except LoginLimitError as exc:
        raise HTTPException(429, str(exc), headers={"Retry-After": "60"}) from exc
    except InvalidCredentialsError as exc:
        raise HTTPException(401, str(exc)) from exc
    except (AuthError, OSError) as exc:
        logger.error("Administrator login unavailable: {}", exc)
        raise HTTPException(503, "管理员凭据不可用，请通过命令行重新设置") from exc
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/api",
    )
    return {"username": body.username}


@router.get("/session")
async def session(username: Annotated[str, Depends(administrator)]) -> dict[str, str]:
    """Return the currently authenticated administrator."""
    return {"username": username}


@router.post("/logout")
async def logout(
    request: Request, response: Response, auth: AuthDep
) -> dict[str, bool]:
    """Revoke the session and remove its browser cookie."""
    await auth.logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/api")
    return {"ok": True}
