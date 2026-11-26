"""Merge application settings into the native namespace and validate entries."""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from .extensions import disabled_modules, extension_records
from .models import Config, ConfigError, ConfigValidationError, Issue, Target


def validate(
    settings: Config,
    models: Mapping[tuple[str, str], type[BaseModel]],
    *,
    present: frozenset[str] | None = None,
) -> None:
    """Check merged native values with exposed models without applying them.

    Disabled models and unregistered Adapter models are skipped. With a presence
    snapshot, absent entries and their options are excluded. Error locations and
    types omit configuration values and validator messages.
    """
    values = native(settings, present=present)
    records = {
        section: extension_records(settings, section)
        for section in ("plugins", "adapters")
    }
    configured = {*records["plugins"], *records["adapters"]}
    disabled = {
        section: disabled_modules(settings, section)
        for section in ("plugins", "adapters")
    }
    for (section, name), model in models.items():
        if section in {"plugins", "adapters"} and (
            (present is not None and name not in present and name in configured)
            or (section == "adapters" and name not in records["adapters"])
            or blocked_by(name, disabled[section])
        ):
            continue
        try:
            model.model_validate(values)
        except ValidationError as exc:
            fields = ", ".join(
                ".".join(str(part) for part in error["loc"]) + ": " + error["type"]
                for error in exc.errors(include_url=False, include_input=False)[:10]
            )
            message = f"{section}.{name} 配置校验失败：{fields}"
            target = Target.model_validate(
                {
                    "section": section,
                    "module": name if section in {"plugins", "adapters"} else None,
                }
            )
            issues = tuple(
                Issue(target=target, path=tuple(error["loc"]), code=error["type"])
                for error in exc.errors(include_url=False, include_input=False)[:10]
            )
            raise ConfigValidationError(message, issues) from exc


def blocked_by(module: str, blacklist: tuple[str, ...]) -> str | None:
    """Return the most specific loading blacklist rule for a module or child."""
    return max(
        (rule for rule in blacklist if module == rule or module.startswith(f"{rule}.")),
        key=len,
        default=None,
    )


def native(config: Config, *, present: frozenset[str] | None = None) -> dict[str, Any]:
    """Combine owner fields into the native configuration namespace.

    Conflicting fields are rejected before framework initialization. Nested
    values remain intact for native Pydantic plugin configuration models.
    LocalStore defaults to instance-local paths unless explicitly configured.
    Supplying a disk presence snapshot excludes retained options for absent entries.
    Without a snapshot this function only checks the declared merge.
    """
    values = dict(config.nonebot)
    owners = dict.fromkeys(values, "nonebot")
    records = {
        section: extension_records(config, section)
        for section in ("plugins", "adapters")
    }
    disabled = {
        section: disabled_modules(config, section)
        for section in ("plugins", "adapters")
    }
    for section, section_records in records.items():
        for name, (_owner, entry) in section_records.items():
            if (present is not None and name not in present) or blocked_by(
                name, disabled[section]
            ):
                continue
            for key, value in entry.config.items():
                if key in values and values[key] != value:
                    message = (
                        f"配置字段 {key} 在 {owners[key]} 与 {section}.{name} 中冲突"
                    )
                    raise ConfigError(message)
                values[key] = value
                owners[key] = f"{section}.{name}"
    values.setdefault("localstore_use_cwd", True)
    return values
