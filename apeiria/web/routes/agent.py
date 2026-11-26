"""Expose the Harness settings and explicitly configured model choices."""

import json
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
)
from fastapi import (
    Path as PathParam,
)
from pydantic import BaseModel, ConfigDict, Field

from apeiria import config
from apeiria.extensions.activation.loader import config_models
from apeiria.extensions.inventory.presence import present_modules
from apeiria.harness import (
    AgentInspection,
    AgentSurface,
    AttentionConfiguration,
    AttentionConflictError,
    AttentionOverride,
    AttentionPolicy,
    DailyObservation,
    DailyObservationFilters,
    HarnessError,
    Persona,
    PersonaConflictError,
    PersonaDraft,
    PersonaSelection,
    ReplyFailure,
    RunMaterialChunk,
    RunObservation,
    RunTracePage,
)
from apeiria.harness import Settings as HarnessSettings
from apeiria.messaging import MAX_CURSOR, MAX_PAGE_SIZE, MessageError
from apeiria.web.deps import HarnessDep, InspectionDep, RootDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/agent", dependencies=[Depends(administrator)])


class ModelChoice(BaseModel):
    """Describe one configured model without exposing its credential reference."""

    value: str
    label: str
    available: bool


class SettingsView(BaseModel):
    """Return saved and running settings with non-secret model choices."""

    revision: str
    settings: HarnessSettings
    models: tuple[ModelChoice, ...]
    models_enabled: bool
    applied: bool | None
    running_settings: HarnessSettings | None


class SettingsDraft(BaseModel):
    """Bind an agent-only replacement to the configuration revision it read."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    settings: HarnessSettings


class AttentionView(BaseModel):
    """Show local choices alongside the process defaults they follow."""

    configuration: AttentionConfiguration
    defaults: AttentionPolicy
    effective: AttentionPolicy


class AttentionDraft(BaseModel):
    """Replace nullable local choices without changing any global configuration."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    overrides: AttentionOverride


class PersonaDefaultDraft(BaseModel):
    """Bind a global default selection to the revision the editor observed."""

    model_config = ConfigDict(extra="forbid")

    persona_id: str = Field(min_length=1, max_length=64)
    expected_revision: int = Field(ge=1)


class PersonaPage(BaseModel):
    """Return one stable page of persona definitions."""

    items: tuple[Persona, ...]
    next_after: str | None


class RunInspection(BaseModel):
    """Join one retained summary with the Harness owner's safe timeline page."""

    summary: RunObservation
    timeline: RunTracePage


def _attention_view(
    harness: AgentSurface, configuration: AttentionConfiguration
) -> AttentionView:
    """Resolve the saved resource against running defaults rather than pending YAML."""
    defaults = harness.attention_defaults()
    return AttentionView(
        configuration=configuration,
        defaults=defaults,
        effective=configuration.overrides.apply(defaults),
    )


@router.get("/personas")
async def read_personas(
    harness: HarnessDep,
    after: str = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> PersonaPage:
    """Read a stable page without starting Harness execution resources."""
    try:
        items = await harness.list_personas(after=after, limit=limit)
    except HarnessError as exc:
        raise HTTPException(503, "人格列表无法读取") from exc
    return PersonaPage(
        items=items,
        next_after=items[-1].id if len(items) == limit else None,
    )


@router.get("/personas/default")
async def read_persona_default(harness: HarnessDep) -> PersonaSelection:
    """Read the global default definition and its independent revision."""
    try:
        return await harness.default_persona()
    except HarnessError as exc:
        raise HTTPException(503, "默认人格无法读取") from exc


@router.get("/personas/{identity}")
async def read_persona(identity: str, harness: HarnessDep) -> Persona:
    """Read one exact persona identity without title-based fallback."""
    try:
        persona = await harness.get_persona(identity)
    except HarnessError as exc:
        raise HTTPException(503, "人格无法读取") from exc
    if persona is None:
        raise HTTPException(404, "未找到人格")
    return persona


@router.get("/personas/by-operation/{operation_id}")
async def read_persona_operation(
    operation_id: Annotated[str, PathParam(min_length=1, max_length=128)],
    harness: HarnessDep,
) -> Persona:
    """Resolve one create result by its exact idempotency key."""
    try:
        persona = await harness.persona_operation(operation_id)
    except HarnessError as exc:
        raise HTTPException(503, "人格创建结果无法核对") from exc
    if persona is None:
        raise HTTPException(404, "该创建操作尚无已保存的人格")
    return persona


@router.put("/personas/default")
async def save_persona_default(
    body: PersonaDefaultDraft, harness: HarnessDep
) -> PersonaSelection:
    """Change the default selection with optimistic revision checking."""
    try:
        return await harness.set_default_persona(
            body.persona_id, expected_revision=body.expected_revision
        )
    except PersonaConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except HarnessError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/personas", status_code=201)
async def create_persona(
    body: PersonaDraft,
    harness: HarnessDep,
    operation_id: Annotated[
        str, Header(alias="Idempotency-Key", min_length=1, max_length=128)
    ],
) -> Persona:
    """Create or reconcile an exact persona submission by its operation key."""
    try:
        return await harness.create_persona(body, operation_id=operation_id)
    except PersonaConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except HarnessError as exc:
        raise HTTPException(503, "人格创建未确认，请读取列表核对") from exc


@router.put("/personas/{identity}")
async def save_persona(
    identity: str, body: PersonaDraft, request: Request, harness: HarnessDep
) -> Persona:
    """Save one persona definition without changing its identity or default."""
    expected_revision = request.headers.get("If-Match")
    if expected_revision is None or not expected_revision.isdecimal():
        raise HTTPException(428, "保存人格需要提供读取时的 If-Match 版本")
    try:
        return await harness.edit_persona(
            identity,
            body,
            expected_revision=int(expected_revision),
        )
    except PersonaConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except HarnessError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/channels/{channel_id}/attention")
async def read_attention(channel_id: int, harness: HarnessDep) -> AttentionView:
    """Read per-channel overrides without requiring an enabled agent or model."""
    try:
        configuration = await harness.attention_configuration(channel_id)
    except MessageError as exc:
        raise HTTPException(404, "会话不存在") from exc
    except HarnessError as exc:
        raise HTTPException(503, "会话参与设置无法读取，请核对执行事实") from exc
    return _attention_view(harness, configuration)


@router.put("/channels/{channel_id}/attention")
async def save_attention(
    channel_id: int, body: AttentionDraft, harness: HarnessDep
) -> AttentionView:
    """Apply a revision-checked override to the next attention reservation only."""
    try:
        configuration = await harness.configure_attention(
            channel_id, body.overrides, expected_revision=body.expected_revision
        )
    except AttentionConflictError as exc:
        raise HTTPException(409, "会话参与设置已被修改，请重新读取后再保存") from exc
    except MessageError as exc:
        raise HTTPException(404, "会话不存在") from exc
    except HarnessError as exc:
        raise HTTPException(503, "会话参与设置保存未确认，请重新读取核对") from exc
    return _attention_view(harness, configuration)


@router.get("/observations/runs")
async def read_run_observations(
    inspection: InspectionDep,
    channel_id: int | None = None,
    before_retention_at_ms: int | None = None,
    before_run_id: str | None = None,
    limit: int = 50,
) -> list[RunObservation]:
    """Read bounded content-free run summaries and their Messaging references."""
    if (before_retention_at_ms is None) != (before_run_id is None):
        raise HTTPException(422, "分页游标需要保留时间与 Run 标识")
    before = (
        (before_retention_at_ms, before_run_id)
        if before_retention_at_ms is not None and before_run_id is not None
        else None
    )
    try:
        return list(
            await inspection.runs(channel_id=channel_id, before=before, limit=limit)
        )
    except HarnessError as exc:
        raise HTTPException(422, "Run 观测查询范围无效") from exc


@router.get("/observations/reply-failures")
async def read_reply_failures(
    inspection: InspectionDep,
    channel_id: Annotated[int, Query(ge=1, le=MAX_CURSOR)],
    message_ids: Annotated[
        list[Annotated[int, Query(ge=1, le=MAX_CURSOR)]],
        Query(min_length=1, max_length=MAX_PAGE_SIZE),
    ],
) -> tuple[ReplyFailure, ...]:
    """Read only confirmed AI failures for the current conversation inputs."""
    return await inspection.reply_failures(channel_id, tuple(message_ids))


@router.get("/observations/runs/{run_id}")
async def read_run_inspection(
    run_id: str,
    inspection: InspectionDep,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> RunInspection:
    """Read a terminal summary and one bounded owner-projected fact page."""
    summary = await _run_summary(inspection, run_id)
    try:
        timeline = await inspection.trace(run_id, after=after, limit=limit)
    except HarnessError as exc:
        raise HTTPException(409, "执行过程无法核实") from exc
    return RunInspection(summary=summary, timeline=timeline)


@router.get("/observations/runs/{run_id}/steps/{step_id}/materials/{part}")
async def read_model_material(
    run_id: str,
    step_id: str,
    part: Literal["input", "parameters", "output"],
    inspection: InspectionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    length: Annotated[int, Query(ge=4, le=65536)] = 65536,
) -> RunMaterialChunk:
    """Read one bounded model material only while its run summary is retained."""
    await _run_summary(inspection, run_id)
    try:
        return await inspection.model_material(
            run_id, step_id, part, offset=offset, length=length
        )
    except HarnessError as exc:
        raise HTTPException(409, "模型材料无法核实") from exc


@router.get(
    "/observations/runs/{run_id}/steps/{step_id}/tools/{call_id}/materials/{part}"
)
async def read_tool_material(
    run_id: str,
    step_id: str,
    call_id: str,
    part: Literal["review", "arguments", "execution", "result"],
    inspection: InspectionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    length: Annotated[int, Query(ge=4, le=65536)] = 65536,
) -> RunMaterialChunk:
    """Read one bounded tool material paired by its persisted model call ID."""
    await _run_summary(inspection, run_id)
    try:
        return await inspection.tool_call_material(
            run_id,
            step_id,
            call_id,
            part,
            offset=offset,
            length=length,
        )
    except HarnessError as exc:
        raise HTTPException(409, "工具材料无法核实") from exc


async def _run_summary(inspection: AgentInspection, run_id: str) -> RunObservation:
    """Require an exact terminal summary before returning any run-owned detail."""
    try:
        summary = await inspection.run_summary(run_id)
    except HarnessError as exc:
        raise HTTPException(422, "Run 标识无效") from exc
    if summary is None:
        raise HTTPException(404, "执行摘要不存在或已过期")
    return summary


@router.get("/observations/daily")
async def read_daily_observations(
    inspection: InspectionDep,
    filters: Annotated[DailyObservationFilters, Query()],
) -> list[DailyObservation]:
    """Read identity-free daily metrics without starting Harness resources."""
    try:
        return list(await inspection.daily(filters))
    except HarnessError as exc:
        raise HTTPException(422, "日观测查询范围无效") from exc


@router.get("/settings")
def read_settings(root: RootDep, harness: HarnessDep) -> SettingsView:
    """Read Harness settings and non-secret choices from the saved configuration."""
    try:
        snapshot = config.load(root / "data/config.yaml")
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "Agent 设置无法读取，请检查配置文件") from exc
    return _view(snapshot, harness)


@router.put("/settings")
def save_settings(
    body: SettingsDraft, root: RootDep, harness: HarnessDep
) -> SettingsView:
    """Save only Harness values while preserving all other Apeiria settings."""
    path = root / "data/config.yaml"
    try:
        current = config.load(path)
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "Agent 设置无法读取，请检查配置文件") from exc
    if current.revision != body.expected_revision:
        raise HTTPException(409, "配置已被修改，请重新读取后再保存")

    target = config.Target(section="apeiria")
    try:
        values = config.read_module(path, target).values
        values["harness"] = body.settings.model_dump(mode="json")
        config.save_module(
            path,
            target,
            values,
            expected_revision=body.expected_revision,
            models=config_models(current.config),
            present=present_modules(current.config, root),
        )
        saved = config.load(path)
    except config.ConfigConflictError as exc:
        raise HTTPException(409, "配置已被修改，请重新读取后再保存") from exc
    except config.ConfigValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except config.ConfigError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, "Agent 设置保存结果未确认，请重新读取核对") from exc

    return _view(saved, harness)


def _view(snapshot: config.Snapshot, harness: AgentSurface) -> SettingsView:
    """Build a secret-free projection against the exact running Harness settings."""
    models = snapshot.config.apeiria.models
    choices = tuple(
        ModelChoice(
            value=json.dumps([supplier_id, model_key], separators=(",", ":")),
            label=f"{supplier.name} · {model.id}",
            available=models.enabled and supplier.enabled and model.enabled,
        )
        for supplier_id, supplier in snapshot.config.apeiria.models.suppliers.items()
        for model_key, model in supplier.models.items()
    )
    current_harness = snapshot.config.apeiria.harness
    running = harness.settings
    return SettingsView(
        revision=snapshot.revision,
        settings=current_harness,
        models=choices,
        models_enabled=models.enabled,
        applied=(current_harness == running) if running is not None else None,
        running_settings=running,
    )
