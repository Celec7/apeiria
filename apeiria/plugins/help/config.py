"""Define native plugin configuration and validate its policy."""

from pydantic import BaseModel, Field


class Options(BaseModel):
    """Configure the native help menu and its matcher priority."""

    priority: int = 5
    """NoneBot matcher priority; lower values run earlier after restart."""

    title: str = "功能菜单"
    """Heading displayed above the public plugin list."""
    hidden: tuple[str, ...] = ()
    """Exact plugin module, identifier or display names excluded from help."""


class Config(BaseModel):
    """Keep help settings together in the native configuration namespace."""

    help: Options = Field(default_factory=Options)
    """Menu title and plugin visibility settings."""
