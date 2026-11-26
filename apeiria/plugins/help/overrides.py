"""Load an atomic local presentation overlay for the native help menu."""

from pathlib import Path

import nonebot_plugin_localstore as store
import yaml
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class Entry(BaseModel):
    """Describe a presentation override or manually documented trigger."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str | None = None
    description: str | None = None
    hidden: bool = False


class Plugin(BaseModel):
    """Customize one already visible plugin without altering its matchers."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str | None = None
    description: str | None = None
    group: str | None = None
    order: int = 0
    hidden: bool = False
    replace: bool = False
    entries: dict[str, Entry] = Field(default_factory=dict)
    extra: tuple[Entry, ...] = ()

    @field_validator("extra")
    @classmethod
    def named_extra(cls, value: tuple[Entry, ...]) -> tuple[Entry, ...]:
        """Reject manual entries that cannot be identified in the menu."""
        if any(not entry.name for entry in value):
            message = "每条手写入口都需要 name"
            raise ValueError(message)
        return value


class Menu(BaseModel):
    """Validate the entire overlay before making it visible."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    plugins: dict[str, Plugin] = Field(default_factory=dict)


class OverlayError(ValueError):
    """Report a rejected candidate without replacing the active overlay."""


PATH: Path = store.get_plugin_data_dir() / "menu.yaml"
_active: Menu | None = None


def reload() -> Menu:
    """Atomically activate a validated file; a missing file selects an empty overlay."""
    global _active  # noqa: PLW0603 - one native plugin owns this snapshot.
    try:
        if not PATH.exists():
            candidate = Menu()
        else:
            with PATH.open("rb") as source:
                raw = source.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise OverlayError("文件超过 1 MiB")  # noqa: TRY003
            candidate = Menu.model_validate(yaml.safe_load(raw) or {})
    except (OSError, UnicodeError, yaml.YAMLError, ValidationError, ValueError) as exc:
        raise OverlayError(f"菜单文件无效：{exc}") from exc
    _active = candidate
    return candidate


def current() -> Menu:
    """Use the first valid file or an empty snapshot until an explicit reload."""
    global _active  # noqa: PLW0603 - initial load is isolated from later reload failures.
    if _active is None:
        try:
            return reload()
        except OverlayError as exc:
            logger.warning("Help menu overlay could not be loaded: {}", exc)
            _active = Menu()
    return _active
