"""Define native plugin configuration and validate its policy."""

import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TARGETS = 32

MIN_USER_CODEPOINT = 32


class Target(BaseModel):
    """Identify a private recipient and, when needed, its sending Bot."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    platform: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_.+%~-]+$")
    """Adapter and underlying platform name, such as webchat or satori.discord."""
    user: str = Field(min_length=1, max_length=128)
    """Private recipient ID; WebChat recipients must already have a conversation."""
    bot: str | None = Field(default=None, min_length=1, max_length=256)
    """Sending Bot ID; omitted uses the source Bot or the only destination Bot."""

    @model_validator(mode="after")
    def identity(self) -> Target:
        """Reject identities that would be silently rewritten by a native adapter."""
        if self.platform == "onebot":
            reason = "OneBot 目标必须指定 onebot.v11 或 onebot.v12"
            raise ValueError(reason)
        patterns = {
            "onebot.v11": r"[1-9][0-9]*",
            "onebot.v12": r"[1-9][0-9]*",
            "webchat": r"[a-zA-Z0-9_-]+",
        }
        pattern = patterns.get(self.platform)
        if (pattern and re.fullmatch(pattern, self.user) is None) or any(
            ord(character) < MIN_USER_CODEPOINT for character in self.user
        ):
            reason = "目标用户标识无效"
            raise ValueError(reason)
        return self


class Options(BaseModel):
    """Configure destinations, source prefix and admission limits."""

    priority: int = 5
    """NoneBot matcher priority; lower values run earlier after restart."""

    model_config = ConfigDict(extra="forbid")
    targets: tuple[Target, ...] = Field(default=(), max_length=MAX_TARGETS)
    """Private destinations; empty sends to configured same-platform superusers."""
    count: int = Field(default=3, ge=0)
    """Maximum attempts per platform user in the window; zero disables limiting."""
    window: float = Field(default=60, gt=0, allow_inf_nan=False)
    """Sliding admission window in seconds; failed or unknown attempts also count."""
    prefix: str = Field(default="", max_length=4096)
    """Optional plain text placed before the source description and message body."""


class Config(BaseModel):
    """Expose relay configuration to the native plugin and structured forms."""

    relay: Options = Field(default_factory=Options)
    """One-way feedback delivery policy; edits take effect after restart."""
