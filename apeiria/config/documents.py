"""Edit one revision-bound section or module fragment of the YAML document."""

import hashlib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from apeiria.extension_entries import Entry, parse_groups
from apeiria.files import locked, write

from .extensions import extension_records, put_extension
from .models import Config, ConfigConflictError, ConfigError, Fragment, Source, Target
from .native_config import validate
from .store import _check_values, parse, read


def read_module(path: Path, target: Target) -> Fragment:
    """Read a module fragment without filling model defaults or importing it."""
    source = read(path)
    return _fragment(source, target)


def check_module(
    path: Path,
    target: Target,
    values: dict[str, Any],
    *,
    expected_revision: str,
    models: Mapping[tuple[str, str], type[BaseModel]],
    present: frozenset[str] | None = None,
    owner_of: Callable[[str], str] | None = None,
) -> Fragment:
    """Validate a scoped draft with an optional disk-presence snapshot."""
    source, settings, raw = _module_source(
        path,
        target,
        values,
        expected_revision,
        models,
        present=present,
        owner_of=owner_of,
    )
    fragment = _fragment(source, target, settings=settings, raw=raw)
    return Fragment(fragment.values, expected_revision, fragment.registered)


def save_module(
    path: Path,
    target: Target,
    values: dict[str, Any],
    *,
    expected_revision: str,
    models: Mapping[tuple[str, str], type[BaseModel]],
    present: frozenset[str] | None = None,
    owner_of: Callable[[str], str] | None = None,
) -> Fragment:
    """Save a scoped draft with optional presence checks under the file lock."""
    with locked(path):
        source, settings, raw = _module_source(
            path,
            target,
            values,
            expected_revision,
            models,
            present=present,
            owner_of=owner_of,
        )
        write(path, source.text.encode("utf-8"), replace=True)
        return _fragment(source, target, settings=settings, raw=raw)


def forget_module(
    path: Path,
    target: Target,
    *,
    expected_revision: str,
    models: Mapping[tuple[str, str], type[BaseModel]],
    present: frozenset[str] | None = None,
) -> Fragment:
    """Remove one plugin entry and its saved policy under a revision guard.

    Clearing a plugin's parameters remains a normal empty-value save and keeps
    its load policy. Forgetting removes both values and policy, restoring
    NoneBot's default permission for a future native ``require()`` call.
    """
    if target.section != "plugins":
        raise ConfigError("此操作仅适用于插件")
    module = target.module
    assert module is not None  # Target validates plugin module presence.
    return forget_extensions(
        path,
        {"plugins": (module,)},
        expected_revision=expected_revision,
        models=models,
        present=present,
    )


def forget_extensions(
    path: Path,
    entries: Mapping[Literal["plugins", "adapters"], Sequence[str]],
    *,
    expected_revision: str,
    models: Mapping[tuple[str, str], type[BaseModel]],
    present: frozenset[str] | None = None,
) -> Fragment:
    """Remove selected plugin and Adapter entries in one revision-bound write.

    The operation removes saved values and load policy for exactly the selected
    modules. Plugin removal restores NoneBot's default dependency permission;
    Adapter removal only drops its explicit registration.
    """
    normalized = _normalize_forget_entries(entries)
    with locked(path):
        source = read(path)
        if source.revision != expected_revision:
            message = "配置已被修改，请重新加载后再清除扩展记录"
            raise ConfigConflictError(message)
        settings = parse(source.text)
        records = _validate_forget_entries(settings, normalized)
        raw = yaml.safe_load(source.text)
        _forget_grouped_entries(settings, raw, normalized, records)
        text = yaml.safe_dump(raw, allow_unicode=True, sort_keys=False)
        candidate = parse(text)
        validate(candidate, models, present=present)
        write(path, text.encode("utf-8"), replace=True)
        return Fragment(
            {}, hashlib.sha256(text.encode("utf-8")).hexdigest(), registered=False
        )


def _normalize_forget_entries(
    entries: Mapping[Literal["plugins", "adapters"], Sequence[str]],
) -> dict[Literal["plugins", "adapters"], tuple[str, ...]]:
    """Deduplicate the selected record identities before locking the source."""
    normalized = {
        section: tuple(dict.fromkeys(modules))
        for section, modules in entries.items()
        if modules
    }
    if not normalized or any(
        section not in {"plugins", "adapters"} for section in entries
    ):
        raise ConfigError("没有有效的扩展记录可清除")
    return normalized


def _validate_forget_entries(
    settings: Config,
    entries: Mapping[Literal["plugins", "adapters"], Sequence[str]],
) -> dict[Literal["plugins", "adapters"], dict[str, tuple[str, Entry]]]:
    """Require every selected record and its package owner to be known."""
    records = {section: extension_records(settings, section) for section in entries}
    validated: dict[Literal["plugins", "adapters"], dict[str, tuple[str, Entry]]] = {
        section: {} for section in entries
    }
    for section, modules in entries.items():
        for module in modules:
            record = records[section].get(module)
            if record is None:
                raise ConfigError("没有可清除的扩展记录")
            owner, entry = record
            if owner is None:
                raise ConfigError("扩展配置来源无法确认，不能清除记录")
            validated[section][module] = (owner, entry)
    return validated


def _forget_grouped_entries(
    settings: Config,
    raw: dict[str, Any],
    entries: Mapping[Literal["plugins", "adapters"], Sequence[str]],
    records: Mapping[Literal["plugins", "adapters"], Mapping[str, tuple[str, Entry]]],
) -> None:
    """Delete selected package-owned entry records and empty groups."""
    for section, modules in entries.items():
        groups = {
            name: group.model_dump(exclude_unset=True)
            for name, group in parse_groups(getattr(settings, section)).items()
        }
        for module in modules:
            owner = records[section][module][0]
            del groups[owner]["entries"][module]
            if not groups[owner]["entries"]:
                del groups[owner]
        raw[section] = groups


def _fragment(
    source: Source,
    target: Target,
    *,
    settings: Config | None = None,
    raw: dict[str, Any] | None = None,
) -> Fragment:
    """Detach raw values and indicate whether the file contains the owner."""
    settings = settings if settings is not None else parse(source.text)
    parsed = raw if raw is not None else yaml.safe_load(source.text)
    values = parsed.get(target.section, {})
    registered = True
    if target.module is not None:
        record = extension_records(settings, target.section).get(target.module)
        values = record[1].config if record else {}
        registered = record is not None
    return Fragment(values, source.revision, registered)


def _module_source(
    path: Path,
    target: Target,
    values: dict[str, Any],
    revision: str,
    models: Mapping[tuple[str, str], type[BaseModel]],
    *,
    present: frozenset[str] | None,
    owner_of: Callable[[str], str] | None,
) -> tuple[Source, Config, dict[str, Any]]:
    """Preserve the document outside a scoped replacement before native validation."""
    source = read(path)
    if source.revision != revision:
        message = "配置已被修改，请重新加载后合并草稿再保存"
        raise ConfigConflictError(message)
    settings = parse(source.text)
    _check_values(values)
    raw = yaml.safe_load(source.text)
    if target.module is not None:
        records = extension_records(settings, target.section)
        known_plugin = (
            target.section == "plugins" and (target.section, target.module) in models
        )
        if target.module not in records and not known_plugin:
            message = "请先在扩展管理登记该加载项，再编辑模块配置"
            raise ConfigError(message)
        record = records.get(target.module)
        if record is None:
            if owner_of is None:
                raise ConfigError("请先登记此入口的配置归属")
            try:
                owner = owner_of(target.module)
            except ValueError as exc:
                raise ConfigError(str(exc)) from exc
            entry = Entry(
                load=(
                    "enabled"
                    if target.section == "adapters" or owner in {"@builtin", "@local"}
                    else "dependency"
                ),
                config=values,
            )
            put_extension(settings, target.section, target.module, entry, owner=owner)
        else:
            put_extension(
                settings,
                target.section,
                target.module,
                record[1].model_copy(update={"config": values}),
            )
        raw[target.section] = getattr(settings, target.section)
    else:
        raw[target.section] = dict(values)
        if target.section == "apeiria":
            raw[target.section].setdefault(
                "config_version", settings.apeiria.config_version
            )
    text = yaml.safe_dump(raw, allow_unicode=True, sort_keys=False)
    candidate = parse(text)
    validate(candidate, models, present=present)
    return (
        Source(text, hashlib.sha256(text.encode("utf-8")).hexdigest()),
        candidate,
        raw,
    )
