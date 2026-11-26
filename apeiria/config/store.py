"""Read, validate and atomically save the application's YAML source."""

import hashlib
import math
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from apeiria.files import locked, write
from apeiria.platforms import PlatformIdentity

from .models import (
    MAX_SOURCE_SIZE,
    MAX_VALUE_COUNT,
    MAX_VALUE_DEPTH,
    Config,
    ConfigConflictError,
    ConfigError,
    ConfigValidationError,
    Issue,
    Snapshot,
    Source,
    Target,
)


def read(path: Path) -> Source:
    """Read editable UTF-8 source even when its configuration is invalid."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_SOURCE_SIZE + 1)
        if len(raw) > MAX_SOURCE_SIZE:
            message = "配置文件不能超过 1 MiB"
            raise ConfigError(message)
        text = raw.decode("utf-8")
    except FileNotFoundError as exc:
        message = "配置不存在，请先运行 apeiria init"
        raise ConfigError(message) from exc
    except UnicodeError as exc:
        message = "配置文件必须使用 UTF-8 编码"
        raise ConfigError(message) from exc
    return Source(text, hashlib.sha256(raw).hexdigest())


def parse(text: str) -> Config:
    """Validate bounded YAML containing only JSON-compatible configuration values."""
    if len(text.encode("utf-8")) > MAX_SOURCE_SIZE:
        message = "配置文件不能超过 1 MiB"
        raise ConfigError(message)
    try:
        raw = yaml.safe_load(text)
        _check_values(raw)
        if (
            not isinstance(raw, dict)
            or not isinstance(raw.get("apeiria"), dict)
            or "config_version" not in raw["apeiria"]
        ):
            message = "配置缺少显式格式版本，请使用 config_version: 2"
            raise ConfigError(message)
        settings = Config.model_validate(raw)
    except ValidationError as exc:
        message = "配置格式或字段无效，请检查 YAML 和配置结构"
        raise ConfigValidationError(message, _structural_issues(exc)) from exc
    except (yaml.YAMLError, RecursionError) as exc:
        message = "配置格式或字段无效，请检查 YAML 和配置结构"
        raise ConfigError(message) from exc
    _validate_superusers(settings.nonebot.get("superusers", []))
    return settings


def _validate_superusers(raw: object) -> None:
    """Locate an invalid persisted grant in the canonical configuration."""
    target = Target(section="nonebot")
    if not isinstance(raw, list):
        message = "nonebot.superusers 必须是完整平台身份列表"
        raise ConfigValidationError(
            message, (Issue(target, ("superusers",), "list_type"),)
        )
    for index, value in enumerate(raw):
        try:
            PlatformIdentity.parse_registered(value)
        except (TypeError, ValueError) as exc:
            message = f"nonebot.superusers[{index}] 必须使用已知平台的完整身份"
            issues = (
                Issue(target, ("superusers", index), "invalid_platform_identity"),
            )
            raise ConfigValidationError(message, issues) from exc


def _structural_issues(exc: ValidationError) -> tuple[Issue, ...]:
    """Project known document owners from structural Pydantic error locations."""
    issues = []
    for error in exc.errors(include_url=False, include_input=False)[:10]:
        path = tuple(error["loc"])
        if not path:
            continue
        section = path[0]
        module = None
        if section in {"plugins", "adapters"}:
            if not path[1:] or not isinstance(path[1], str):
                continue
            module = path[1]
            field_path = path[2:]
        else:
            field_path = path[1:]
        try:
            target = Target.model_validate({"section": section, "module": module})
        except ValidationError:
            continue
        issues.append(Issue(target=target, path=field_path, code=error["type"]))
    return tuple(issues)


def _check_values(raw: Any) -> None:
    """Reject non-JSON YAML values, excessive nesting and recursive aliases."""
    pending = [(raw, 0)]
    count = 0
    while pending:
        value, depth = pending.pop()
        count += 1
        if count + len(pending) > MAX_VALUE_COUNT or depth > MAX_VALUE_DEPTH:
            message = "配置内容过多、嵌套过深或包含循环引用"
            raise ConfigError(message)
        if isinstance(value, dict) and all(isinstance(k, str) for k in value):
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
        elif (
            value is None
            or isinstance(value, (str, bool, int))
            or (isinstance(value, float) and math.isfinite(value))
        ):
            continue
        else:
            message = "配置只支持字符串键及普通对象、列表、字符串、数字、布尔和 null"
            raise ConfigError(message)


def load(path: Path = Path("data/config.yaml")) -> Snapshot:
    """Read a configuration without creating or changing application files."""
    source = read(path)
    return Snapshot(parse(source.text), source.revision)


def save_source(text: str, path: Path, *, expected_revision: str) -> Source:
    """Commit validated source bytes under the same lock as structured saves.

    Invalid existing YAML can be repaired with its current source revision.
    External editors do not participate in this cooperative filesystem lock.
    """
    parse(text)
    with locked(path):
        if read(path).revision != expected_revision:
            message = "配置已被修改，请重新加载后合并草稿再保存"
            raise ConfigConflictError(message)
        write(path, text.encode("utf-8"), replace=True)
        return Source(text, hashlib.sha256(text.encode("utf-8")).hexdigest())


def save(config: Config, path: Path, *, expected_revision: str) -> Snapshot:
    """Save validated configuration only if the source revision still matches."""
    text = _encode(config).decode("utf-8")
    source = save_source(text, path, expected_revision=expected_revision)
    return Snapshot(config, source.revision)


def render(settings: Config) -> str:
    """Serialize a validated document using only fields supported by its format."""
    return _encode(settings).decode("utf-8")


def initialize(path: Path) -> Snapshot:
    """Create a default configuration without replacing existing contents."""
    with locked(path):
        try:
            write(path, _encode(Config()), replace=False)
        except FileExistsError as exc:
            message = "配置已存在，未覆盖已有内容"
            raise ConfigConflictError(message) from exc
        return load(path)


def _encode(config: Config) -> bytes:
    """Serialize native JSON values as readable YAML."""
    raw = config.model_dump(mode="json")
    return yaml.safe_dump(raw, allow_unicode=True, sort_keys=False).encode()
