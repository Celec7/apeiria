"""Define bounded observed user and conversation candidates."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from apeiria.messaging.types import ChannelKind


class Subject(BaseModel):
    """Describe one observed user or conversation in its native namespace."""

    model_config = ConfigDict(frozen=True)
    type: Literal["user", "channel"]
    platform: str
    bot: str
    id: str
    name: str | None = None
    kind: ChannelKind | None = None
    parent: str | None = None


class Subjects(BaseModel):
    """Return finite candidates and ask callers to refine truncated searches."""

    model_config = ConfigDict(frozen=True)
    items: tuple[Subject, ...]
    more: bool
