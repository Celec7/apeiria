"""Configure native management command registration."""

from pydantic import BaseModel, Field


class Options(BaseModel):
    """Set the management matchers' priority without changing permissions."""

    priority: int = 5
    """NoneBot matcher priority; lower values run earlier after restart."""


class Config(BaseModel):
    """Expose management settings in the native configuration namespace."""

    admin: Options = Field(default_factory=Options)
    """Management command settings; changes take effect after restart."""
