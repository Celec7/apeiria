"""Configure native AI trigger cues without owning model or runtime settings."""

from pydantic import BaseModel, Field


class Options(BaseModel):
    """Select explicit textual triggers while preserving native command priority."""

    prefixes: set[str] | None = None
    """Trigger prefixes; None inherits NoneBot command_start after restart."""


class Config(BaseModel):
    """Expose ingress options through native get_plugin_config()."""

    ai: Options = Field(default_factory=Options)
    """AI message trigger options; Harness and Models remain separately configured."""
