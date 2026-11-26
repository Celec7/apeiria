"""Describe package-owned native entries independently of installed state."""

from collections.abc import Mapping
from typing import Annotated, Any, Literal

from packaging.utils import InvalidName, canonicalize_name
from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "MODULE_PATTERN",
    "Entry",
    "ExtensionError",
    "Group",
    "Policy",
    "entry_index",
    "parse_groups",
]

MODULE_PATTERN = r"^[A-Za-z_][A-Za-z0-9_-]*(\.[A-Za-z_][A-Za-z0-9_-]*)*$"
Policy = Literal["enabled", "dependency", "disabled"]
type ModuleName = Annotated[
    str,
    Field(min_length=1, max_length=256, pattern=MODULE_PATTERN),
]


class ExtensionError(ValueError):
    """Report unavailable or incompatible extension project state."""


_LOCAL_GROUPS = frozenset({"@builtin", "@local"})


class Entry(BaseModel):
    """Retain native parameters and explicit loading intent for one entry."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    load: Policy = "dependency"
    config: dict[str, Any] = Field(default_factory=dict)


class Group(BaseModel):
    """Group native entries under one distribution or explicit local source."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    entries: dict[ModuleName, Entry]


def parse_groups(values: Mapping[str, Any]) -> dict[str, Group]:
    """Normalize package identities and reject duplicate entry ownership.

    Reserved source groups retain built-in and local declarations.
    No package or plugin code is imported and installed state is not inferred.
    Loading policy defaults to dependency use, never active startup.

    Args:
        values: Package groups from one native configuration section.

    Raises:
        ExtensionError: A package identity, alias or entry ownership is ambiguous.
        pydantic.ValidationError: A group or entry has an invalid structure.
    """
    result: dict[str, Group] = {}
    for name, value in values.items():
        try:
            identity = (
                name
                if name in _LOCAL_GROUPS
                else canonicalize_name(name, validate=True)
            )
        except (InvalidName, TypeError) as exc:
            raise ExtensionError("扩展配置的包名或来源标识无效") from exc
        if identity in result:
            raise ExtensionError("扩展配置包含指向同一发行包的重复名称")
        result[identity] = Group.model_validate(value)
    entry_index(result)
    return result


def entry_index(groups: Mapping[str, Group]) -> dict[str, tuple[str, Entry]]:
    """Locate each native module in exactly one configuration owner.

    Args:
        groups: Validated package or local source groups.

    Raises:
        ExtensionError: Multiple groups claim one native entry.
    """
    result: dict[str, tuple[str, Entry]] = {}
    for owner, group in groups.items():
        for module, entry in group.entries.items():
            if module in result:
                raise ExtensionError("同一加载入口不能登记在多个扩展配置组中")
            result[module] = owner, entry
    return result
