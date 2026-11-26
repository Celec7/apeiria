"""Expose administrator Models settings, credentials and connection tests."""

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from apeiria import config
from apeiria.credentials import CredentialError
from apeiria.models import (
    EmbeddingModelOption,
    EmbeddingPreparation,
    GenerationRequest,
    GenerationResult,
    ModelError,
    ModelRef,
    ModelSettings,
    RecordError,
    Text,
    Usage,
    UserMessage,
)
from apeiria.models.catalog import (
    CatalogError,
    CatalogPage,
    CatalogRefreshResult,
    SupplierModelListing,
    SupplierPreset,
)
from apeiria.models.embedding.catalog import (
    available_models as available_embedding_models,
)
from apeiria.models.ledger import (
    CallDetail,
    CallFilters,
    CallPage,
    DailyFilters,
    DailyPage,
)
from apeiria.models.ports import ModelAdministration
from apeiria.settings_save import SettingsDraft, SettingsForm
from apeiria.web.deps import (
    CredentialsDep,
    ModelCatalogDep,
    ModelsDep,
    RootDep,
    SettingsSavesDep,
)
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/models", dependencies=[Depends(administrator)])


_CALL_ID_LENGTH = 32
_TEST_PROMPT = "Reply with a brief acknowledgement that the model connection works."
_TEST_OUTPUT_LIMIT = 64
_TEST_TIMEOUT_SECONDS = 30
type Protocol = Literal["chat_completions", "responses", "anthropic_messages"]


class SettingsView(BaseModel):
    """Return credential-free settings and per-supplier configured status."""

    revision: str
    settings: dict[str, Any]
    credentials: dict[str, bool]
    applied: bool
    running_enabled: bool | None
    restart_required: bool


class TestResult(BaseModel):
    """Return only safe model output and usage from one explicit test call."""

    model_config = ConfigDict(extra="forbid")

    call_id: str
    finish: Literal["complete", "truncated", "filtered"]
    text: str
    usage: Usage


class CatalogQuery(BaseModel):
    """Bound catalog search fields in one query object."""

    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=256)
    supplier_id: str | None = Field(default=None, min_length=1, max_length=128)
    protocol: Protocol | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


@router.get("/history")
async def call_history(
    models: ModelsDep, filters: Annotated[CallFilters, Query()]
) -> CallPage:
    """Read safe, paginated call summaries while the Models service is disabled too."""
    try:
        return await models.calls(filters)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/history/{call_id}")
async def call_detail(call_id: str, models: ModelsDep) -> CallDetail:
    """Read a safe call and its supplier attempts without payload content."""
    if len(call_id) != _CALL_ID_LENGTH or any(
        char not in "0123456789abcdef" for char in call_id
    ):
        raise HTTPException(404, "找不到该模型调用")
    result = await models.call(call_id)
    if result is None:
        raise HTTPException(404, "找不到该模型调用")
    return result


@router.get("/costs")
async def daily_costs(
    models: ModelsDep, filters: Annotated[DailyFilters, Query()]
) -> DailyPage:
    """Read durable daily usage and estimated costs without rebuilding from details."""
    try:
        return await models.daily(filters)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/catalog")
def search_catalog(
    catalog: ModelCatalogDep,
    filters: Annotated[CatalogQuery, Query()],
) -> CatalogPage:
    """Search offline model candidates without changing configured models."""
    try:
        return catalog.search(
            query=filters.q,
            supplier_id=filters.supplier_id,
            protocol=filters.protocol,
            offset=filters.offset,
            limit=filters.limit,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/catalog/presets")
def search_presets(catalog: ModelCatalogDep, q: str = "") -> list[SupplierPreset]:
    """Search safe supplier creation templates without activating them."""
    try:
        return list(catalog.presets(query=q))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/embedding/models")
def embedding_models() -> tuple[EmbeddingModelOption, ...]:
    """List supported local retrieval models without loading their runtime."""
    return available_embedding_models()


@router.post("/embedding/prepare")
async def prepare_embedding(models: ModelsDep) -> EmbeddingPreparation:
    """Explicitly download and validate the locally selected embedding model."""
    try:
        return await models.prepare_embedding()
    except ModelError as exc:
        status = 503 if exc.code in {"dependency_missing", "deadline"} else 409
        raise HTTPException(status, {"code": exc.code, "message": str(exc)}) from exc


@router.post("/catalog/refresh")
async def refresh_catalog(catalog: ModelCatalogDep) -> CatalogRefreshResult:
    """Explicitly refresh the local model-candidate cache."""
    try:
        return await catalog.refresh()
    except CatalogError as exc:
        raise HTTPException(502, {"code": exc.code, "message": str(exc)}) from exc


@router.get("/suppliers/{supplier_id}/models")
async def list_supplier_models(
    supplier_id: str,
    root: RootDep,
    credentials: CredentialsDep,
    catalog: ModelCatalogDep,
) -> SupplierModelListing:
    """Fetch live model IDs only after an administrator explicitly requests it."""
    path = root / "data/config.yaml"
    try:
        snapshot = config.load(path)
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "模型配置无法读取，请检查配置文件") from exc
    supplier = snapshot.config.apeiria.models.suppliers.get(supplier_id)
    if supplier is None:
        raise HTTPException(404, "找不到该供应商")
    api_key: str | None = None
    if supplier.credential is not None:
        try:
            api_key = await asyncio.to_thread(credentials.get, supplier.credential)
        except CredentialError:
            return SupplierModelListing(
                status="failed", error_code="invalid_credential"
            )
        except OSError:
            raise HTTPException(503, "凭据库无法读取，请检查文件和权限") from None
    return await catalog.list_supplier_models(supplier, api_key=api_key)


@router.get("/settings")
def read_settings(root: RootDep, models: ModelsDep) -> SettingsView:
    """Read the saved Models form without exposing stored references."""
    try:
        snapshot = config.load(root / "data/config.yaml")
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "模型配置无法读取，请检查配置文件") from exc
    settings = snapshot.config.apeiria.models
    return _settings_view(
        revision=snapshot.revision,
        settings=settings,
        running=_applied_settings(models),
    )


@router.put("/settings")
async def save_settings(
    body: SettingsDraft, models: ModelsDep, saves: SettingsSavesDep
) -> SettingsView:
    """Save settings and secret changes through the ordered owner."""
    try:
        result = await saves.submit(body)
    except ModelError as exc:
        raise HTTPException(503, {"code": exc.code, "message": str(exc)}) from exc
    except (config.ConfigError, CredentialError, ValidationError, OSError) as exc:
        raise _settings_error(exc) from exc

    if result.apply_error is not None:
        applied = _applied_settings(models) == result.settings
        message = (
            "模型配置已保存并应用，但运行收尾未完成；请核对运行状态"
            if applied
            else "模型配置已保存，但当前运行未能应用；运行中仍保留旧设置"
        )
        raise HTTPException(
            503,
            {
                "code": (
                    result.apply_error.code
                    if isinstance(result.apply_error, ModelError)
                    else "unconfirmed"
                ),
                "message": message,
                "revision": result.saved.revision,
                "applied": applied,
            },
        ) from result.apply_error

    return _settings_view(
        revision=result.saved.revision,
        settings=result.settings,
        running=_applied_settings(models),
    )


def _settings_error(error: Exception) -> HTTPException:
    """Map persistence failures to safe settings-specific HTTP responses."""
    if isinstance(error, config.ConfigConflictError):
        return HTTPException(409, str(error))
    if isinstance(error, config.ConfigValidationError):
        return HTTPException(
            422,
            {
                "message": str(error),
                "issues": [
                    {"path": issue.path, "code": issue.code} for issue in error.issues
                ],
            },
        )
    if isinstance(error, ValidationError):
        return HTTPException(
            422,
            {
                "message": "模型配置无效",
                "issues": [
                    {"path": list(issue["loc"]), "code": issue["type"]}
                    for issue in error.errors(
                        include_input=False, include_context=False, include_url=False
                    )
                ],
            },
        )
    if isinstance(error, CredentialError):
        return HTTPException(422, str(error))
    if isinstance(error, config.ConfigError):
        return HTTPException(422, str(error))
    return HTTPException(503, "模型设置保存状态未确认，请重新读取核对后再继续")


@router.post("/test")
async def test(body: ModelRef, models: ModelsDep) -> TestResult:
    """Make one bounded call for the selected configured model.

    The fixed prompt contains no conversation data, tools, or caller-controlled
    generation limits. Any issued call remains in the ordinary Models ledger.
    """
    model_request = GenerationRequest(
        model=body,
        messages=(UserMessage(content=(Text(text=_TEST_PROMPT),)),),
        caller="webui.models",
        purpose="connection_test",
        max_output_tokens=_TEST_OUTPUT_LIMIT,
        timeout=_TEST_TIMEOUT_SECONDS,
        compat=models.compat(body),
    )
    try:
        result = await models.generate(model_request)
    except RecordError as exc:
        raise _test_error(exc, status=503) from exc
    except ModelError as exc:
        status = 409 if exc.code in {"disabled", "unavailable", "credentials"} else 502
        raise _test_error(exc, status=status) from exc
    return TestResult(
        call_id=result.call_id,
        finish=result.finish,
        text=_response_text(result),
        usage=result.usage,
    )


def _response_text(result: GenerationResult) -> str:
    """Return ordinary text while keeping reasoning and opaque blocks private."""
    return "".join(
        item.text for item in result.message.content if isinstance(item, Text)
    )


def _settings_view(
    *, revision: str, settings: ModelSettings, running: ModelSettings | None
) -> SettingsView:
    """Build a browser-safe projection of saved, running and secret facts."""
    return SettingsView(
        revision=revision,
        settings=SettingsForm.from_settings(settings).model_dump(mode="json"),
        credentials={
            identity: supplier.credential is not None
            for identity, supplier in settings.suppliers.items()
        },
        applied=running == settings,
        running_enabled=running.enabled if running is not None else None,
        restart_required=(running is not None and running.enabled != settings.enabled),
    )


def _applied_settings(models: ModelAdministration) -> ModelSettings | None:
    """Read the published Models snapshot without coupling to one service fake."""
    return models.settings_snapshot()


def _test_error(error: ModelError, *, status: int) -> HTTPException:
    """Preserve the call identity and stable category without raw provider data."""
    return HTTPException(
        status,
        detail={
            "code": error.code,
            "message": str(error),
            "call_id": error.call_id,
        },
    )
