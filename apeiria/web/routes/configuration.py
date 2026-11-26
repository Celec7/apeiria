"""Expose one revision-protected configuration source and native model schemas."""

from functools import partial
from pathlib import Path
from typing import Any, Literal

import yaml
from fastapi import APIRouter, Depends, HTTPException
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from apeiria import config
from apeiria.extensions.activation.loader import config_models
from apeiria.extensions.inventory.modules import configuration_owner
from apeiria.extensions.inventory.presence import present_modules
from apeiria.web.deps import RootDep
from apeiria.web.routes.auth import administrator

router = APIRouter(prefix="/config", dependencies=[Depends(administrator)])
MAX_SAFE_INTEGER = (1 << 53) - 1
type Section = Literal["nonebot", "plugins", "adapters", "apeiria"]


class Draft(BaseModel):
    """Accept source text or a complete structured draft without implicit merging."""

    model_config = ConfigDict(extra="forbid")
    source: str | None = Field(default=None, max_length=config.MAX_SOURCE_SIZE)
    values: dict[str, Any] | None = None

    @model_validator(mode="after")
    def one_format(self) -> Draft:
        """Require exactly one representation to avoid ambiguous draft ownership."""
        if (self.source is None) == (self.values is None):
            message = "需要一种配置草稿格式"
            raise ValueError(message)
        return self

    def text(self) -> str:
        """Keep original source or render structured values as ordinary YAML."""
        if self.source is not None:
            return self.source
        return yaml.safe_dump(self.values, allow_unicode=True, sort_keys=False)


class Save(Draft):
    """Bind the saved draft to the file version originally read by its editor."""

    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class Forget(BaseModel):
    """Bind an explicit plugin-record removal to its displayed file revision."""

    model_config = ConfigDict(extra="forbid")
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


def _checked(draft: Draft, root: Path) -> tuple[str, dict[str, Any] | None]:
    """Validate document and exposed native models without mutating runtime state."""
    text = draft.text()
    settings = config.parse(text)
    config.validate(
        settings, config_models(settings), present=present_modules(settings, root)
    )
    return text, _form_values(yaml.safe_load(text))


def _form_values(values: dict[str, Any]) -> dict[str, Any] | None:
    """Keep large integer values out of browser forms to prevent precision loss."""
    pending: list[Any] = [values]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, int) and abs(value) > MAX_SAFE_INTEGER:
            return None
    return values


def _schemas(settings: config.Config | None = None) -> dict[str, Any]:
    """Provide native JSON Schema directly, allowing unsupported models to fall back."""
    schemas: dict[str, Any] = {
        "apeiria": config.schema(config.Settings),
        "nonebot": {},
        "plugins": {},
        "adapters": {},
    }
    schemas["apeiria"].get("properties", {}).pop("config_version", None)
    if settings is None:
        return schemas
    for (section, name), model in config_models(settings).items():
        try:
            schema = config.schema(model)
        except TypeError, ValueError, RecursionError:
            logger.warning("Configuration schema unavailable for {}.{}", section, name)
            continue
        if section == "nonebot":
            schemas[section] = schema
        else:
            schemas[section][name] = schema
    return schemas


@router.get("")
def read(root: RootDep) -> dict[str, Any]:
    """Read actual bytes, retaining invalid source for explicit administrator repair."""
    try:
        source = config.read(root / "data/config.yaml")
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(503, "配置文件无法读取，请检查文件和权限") from exc
    error = None
    values = None
    settings = None
    try:
        settings = config.parse(source.text)
        values = _form_values(yaml.safe_load(source.text))
        config.validate(
            settings,
            config_models(settings),
            present=present_modules(settings, root),
        )
        if values is None:
            error = "配置包含超出浏览器精确范围的整数，请使用 YAML 原文编辑"
    except config.ConfigError as exc:
        error = str(exc)
    return {
        "source": source.text,
        "revision": source.revision,
        "values": values,
        "error": error,
        "schemas": _schemas(settings),
    }


@router.post("/check")
def check(draft: Draft, root: RootDep) -> dict[str, Any]:
    """Validate and translate a draft while retaining the saved file and runtime."""
    try:
        text, values = _checked(draft, root)
    except config.ConfigError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"source": text, "values": values}


@router.put("")
def save(draft: Save, root: RootDep) -> dict[str, Any]:
    """Commit one checked revision and leave runtime application to unified restart."""
    try:
        text, values = _checked(draft, root)
        source = config.save_source(
            text,
            root / "data/config.yaml",
            expected_revision=draft.expected_revision,
        )
    except config.ConfigConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except config.ConfigError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        logger.exception("Configuration save outcome unconfirmed")
        raise HTTPException(
            503, "配置保存结果未确认，请重新读取文件核对后再保存"
        ) from exc
    return {
        "source": source.text,
        "revision": source.revision,
        "values": values,
        "application": "restart_required",
    }


def _target(section: Section, module: str | None) -> config.Target:
    """Validate a fixed document scope without interpreting filesystem paths."""
    try:
        return config.Target(section=section, module=module)
    except ValidationError as exc:
        raise HTTPException(422, "配置目标无效") from exc


def _values(draft: Draft) -> dict[str, Any]:
    """Read one object-shaped fragment without applying any model defaults."""
    if draft.values is not None:
        return draft.values
    try:
        values = yaml.safe_load(draft.source or "")
    except yaml.YAMLError as exc:
        message = "模块 YAML 格式无效"
        raise config.ConfigError(message) from exc
    if not isinstance(values, dict):
        raise config.ConfigError("模块配置必须是对象")
    return values


def _module_payload(
    fragment: config.Fragment,
    target: config.Target,
    models: dict[tuple[str, str], type[BaseModel]],
) -> dict[str, Any]:
    """Expose only the selected module's stored values, source and native schema."""
    model = (
        config.Settings
        if target.section == "apeiria"
        else models.get((target.section, target.module or target.section))
    )
    schema = None
    if model is not None:
        try:
            schema = config.schema(model)
        except TypeError, ValueError, RecursionError:
            logger.warning("Configuration schema unavailable for {}", target)
    if target.section == "apeiria" and schema is not None:
        schema.get("properties", {}).pop("config_version", None)
    values = _form_values(fragment.values)
    return {
        **target.model_dump(),
        "values": values,
        "source": yaml.safe_dump(fragment.values, allow_unicode=True, sort_keys=False),
        "revision": fragment.revision,
        "schema": schema,
        "model_available": model is not None,
        "registered": fragment.registered
        or (target.section == "plugins" and model is not None),
        "error": None
        if values is not None
        else "此模块含超出浏览器精度的整数，请使用原文编辑",
    }


def _module_error(exc: config.ConfigError) -> HTTPException:
    """Return safe validation locations without input values or validator context."""
    if isinstance(exc, config.ConfigConflictError):
        return HTTPException(409, str(exc))
    return HTTPException(
        422,
        {
            "message": str(exc),
            "issues": [
                {
                    "target": issue.target.model_dump(),
                    "path": issue.path,
                    "code": issue.code,
                }
                for issue in exc.issues
            ]
            if isinstance(exc, config.ConfigValidationError)
            else [],
        },
    )


def _targets(
    settings: config.Config,
    models: dict[tuple[str, str], type[BaseModel]],
) -> list[config.Target]:
    """List every configured or loaded destination in one stable order."""
    targets = [config.Target(section="nonebot"), config.Target(section="apeiria")]
    for section in ("plugins", "adapters"):
        names = (set(config.extension_records(settings, section))) | {
            name for owner, name in models if owner == section
        }
        try:
            targets.extend(
                config.Target.model_validate({"section": section, "module": name})
                for name in sorted(names)
            )
        except ValidationError as exc:
            raise HTTPException(422, "配置模块名无效，请使用完整 YAML 修复") from exc
    return targets


@router.get("/modules")
def modules(root: RootDep) -> dict[str, Any]:
    """List configured owners and model availability without returning their values."""
    try:
        snapshot = config.load(root / "data/config.yaml")
        models = config_models(snapshot.config)
    except (config.ConfigError, OSError) as exc:
        raise HTTPException(422, "配置目录无法读取，请使用完整 YAML 检查配置") from exc
    targets = _targets(snapshot.config, models)
    return {
        "revision": snapshot.revision,
        "items": [
            {
                **target.model_dump(),
                "model_available": target.section == "apeiria"
                or (target.section, target.module or target.section) in models,
            }
            for target in targets
        ],
    }


@router.get("/modules/{section}")
@router.get("/modules/{section}/{module}")
def read_module(
    section: Section, root: RootDep, module: str | None = None
) -> dict[str, Any]:
    """Read one owner's saved fragment without exposing other configuration values."""
    target = _target(section, module)
    try:
        fragment = config.read_module(root / "data/config.yaml", target)
        return _module_payload(
            fragment,
            target,
            config_models(config.load(root / "data/config.yaml").config),
        )
    except config.ConfigError as exc:
        raise _module_error(exc) from exc
    except OSError as exc:
        raise HTTPException(503, "模块配置无法读取，请检查文件和权限") from exc


@router.post("/modules/{section}/check")
@router.post("/modules/{section}/{module}/check")
def check_module(
    section: Section, draft: Save, root: RootDep, module: str | None = None
) -> dict[str, Any]:
    """Validate a scoped candidate against the complete saved configuration."""
    target = _target(section, module)
    try:
        settings = config.load(root / "data/config.yaml").config
        models = config_models(settings)
        fragment = config.check_module(
            root / "data/config.yaml",
            target,
            _values(draft),
            expected_revision=draft.expected_revision,
            models=models,
            present=present_modules(settings, root),
            owner_of=partial(configuration_owner, root),
        )
        return _module_payload(fragment, target, models)
    except config.ConfigError as exc:
        raise _module_error(exc) from exc
    except OSError as exc:
        raise HTTPException(503, "模块配置无法校验，请检查文件和权限") from exc


@router.put("/modules/{section}")
@router.put("/modules/{section}/{module}")
def save_module(
    section: Section, draft: Save, root: RootDep, module: str | None = None
) -> dict[str, Any]:
    """Save one fragment atomically and leave its application to a unified restart."""
    target = _target(section, module)
    try:
        settings = config.load(root / "data/config.yaml").config
        models = config_models(settings)
        fragment = config.save_module(
            root / "data/config.yaml",
            target,
            _values(draft),
            expected_revision=draft.expected_revision,
            models=models,
            present=present_modules(settings, root),
            owner_of=partial(configuration_owner, root),
        )
        return {
            **_module_payload(fragment, target, models),
            "application": "restart_required",
        }
    except config.ConfigError as exc:
        raise _module_error(exc) from exc
    except OSError as exc:
        logger.exception("Module configuration save outcome unconfirmed")
        raise HTTPException(503, "配置保存结果未确认，请重新读取核对后再保存") from exc


@router.post("/modules/{section}/{module}/forget")
def forget_module(
    section: Section, module: str, body: Forget, root: RootDep
) -> dict[str, Any]:
    """Remove one plugin's saved parameters and load policy explicitly."""
    target = _target(section, module)
    try:
        settings = config.load(root / "data/config.yaml").config
        fragment = config.forget_module(
            root / "data/config.yaml",
            target,
            expected_revision=body.expected_revision,
            models=config_models(settings),
            present=present_modules(settings, root),
        )
    except config.ConfigError as exc:
        raise _module_error(exc) from exc
    except OSError as exc:
        logger.exception("Plugin record removal outcome unconfirmed")
        raise HTTPException(503, "清除结果未确认，请重新读取核对后再操作") from exc
    else:
        payload = _module_payload(fragment, target, config_models(settings))
        payload["registered"] = False
        return {
            **payload,
            "application": "restart_required",
        }
