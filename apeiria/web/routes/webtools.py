"""Expose administrator settings and explicit connection checks for web tools."""

import asyncio
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, ValidationError

from apeiria import config
from apeiria.credentials import CredentialError
from apeiria.models import ModelError
from apeiria.web.deps import (
    AppliedConfigDep,
    RootDep,
    WebSettingsSavesDep,
    WebToolsDep,
)
from apeiria.web.routes.auth import administrator
from apeiria.web.settings import SettingsDraft, SettingsForm
from apeiria.webtools import Settings, WebError
from apeiria.webtools.config import ProviderName

router = APIRouter(prefix="/webtools", dependencies=[Depends(administrator)])


class SettingsView(BaseModel):
    """Return redacted settings and live activation status."""

    revision: str
    settings: SettingsForm
    credentials: dict[ProviderName, bool]
    applied: bool | None


class ConnectionTest(BaseModel):
    """Select one explicit, bounded provider connection test."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["search", "read"]


@router.get("/settings")
def read_settings(root: RootDep, applied: AppliedConfigDep) -> SettingsView:
    """Read the saved web configuration without revealing credential references."""
    snapshot = _load(root)
    settings = snapshot.config.apeiria.webtools
    active = applied.apeiria.webtools if isinstance(applied, config.Config) else None
    return _view(
        snapshot.revision, settings, applied=active == settings if active else None
    )


@router.put("/settings")
async def save_settings(
    body: SettingsDraft,
    root: RootDep,
    applied: AppliedConfigDep,
    saves: WebSettingsSavesDep,
) -> SettingsView:
    """Persist web settings and immutable credentials without making network calls."""
    path = root / "data/config.yaml"
    try:
        current = config.load(path)
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "网页设置无法读取，请检查配置文件") from exc
    if current.revision != body.expected_revision:
        raise HTTPException(409, "配置已被修改，请重新加载后再保存")
    try:
        saved, settings = await saves.submit(body)
    except ModelError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (config.ConfigError, CredentialError, ValidationError) as exc:
        if isinstance(exc, config.ConfigConflictError):
            raise HTTPException(409, "配置已被修改，请重新加载后再保存") from exc
        raise HTTPException(422, "网页设置保存失败，请检查配置和凭据") from exc
    except OSError as exc:
        logger.exception("Web settings save outcome unconfirmed")
        raise HTTPException(
            503, "网页设置保存结果未确认，请重新读取核对后再继续"
        ) from exc
    active = applied.apeiria.webtools if isinstance(applied, config.Config) else None
    return _view(
        saved.revision, settings, applied=active == settings if active else None
    )


@router.post("/test")
async def test_connection(
    body: ConnectionTest, root: RootDep, service: WebToolsDep
) -> dict[str, object]:
    """Make one explicit test against the currently active selected provider."""
    snapshot = _load(root)
    if snapshot.config.apeiria.webtools != service.settings:
        raise HTTPException(409, "网页设置尚未应用，请重启后再测试")
    cancelled = asyncio.Event()
    deadline = time.monotonic() + 30
    try:
        if body.action == "search":
            result = await service.search(
                ("Apeiria connection test",),
                limit=1,
                deadline=deadline,
                cancelled=cancelled,
            )
            return {
                "action": body.action,
                "provider": service.settings.search_provider,
                "results": len(result.results),
            }
        result = await service.read(
            "https://example.com/", deadline=deadline, cancelled=cancelled
        )
        return {
            "action": body.action,
            "provider": service.settings.reader_provider,
            "characters": len(result.content),
        }
    except WebError as exc:
        raise HTTPException(502, {"code": exc.code, "message": "连接测试失败"}) from exc


def _load(root: Path) -> config.Snapshot:
    """Load the canonical YAML snapshot or return a safe management error."""
    try:
        return config.load(root / "data/config.yaml")
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "网页设置无法读取，请检查配置文件") from exc


def _view(revision: str, settings: Settings, *, applied: bool | None) -> SettingsView:
    """Build the browser-safe projection for provider settings and secret status."""
    return SettingsView(
        revision=revision,
        settings=SettingsForm.from_settings(settings),
        credentials={
            name: provider.credential is not None
            for name, provider in settings.providers.items()
        },
        applied=applied,
    )
