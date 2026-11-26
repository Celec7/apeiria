"""Define native plugin configuration and validate its policy."""

from pydantic import BaseModel, Field


class Options(BaseModel):
    """Control incoming request notification and automatic approval policy."""

    capture_priority: int = 2
    """Priority of incoming request and notice matchers; applied after restart."""
    command_priority: int = 3
    """Priority of owner commands and quoted replies; applied after restart."""
    enabled: bool = True
    """Whether to capture and handle incoming supported native requests."""
    notify: bool = True
    """Notify same-platform superusers; disabling also silences automatic failures."""
    auto_approve: bool = False
    """Whether to approve friend requests automatically; success stays silent."""


class Config(BaseModel):
    """Expose request policy through the native configuration namespace."""

    requests: Options = Field(default_factory=Options)
    """Friend requests, group applications and group invitations."""
