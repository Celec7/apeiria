"""Describe conversation modes, native input and persistent dispatch outcomes."""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from nonebot.exception import ActionFailed
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from apeiria.messaging import MAX_CURSOR, ChannelKey, Message

BOT_ID = "webchat"
MAX_NAME_LENGTH = 128
DispatchStatus = Literal["recorded", "dispatching", "processed", "unknown"]


class ChatError(ActionFailed):
    """Reject an unavailable conversation or conflicting definition."""

    def __init__(self, message: str) -> None:
        """Retain the WebChat adapter identity and the existing message text."""
        self.message = message
        super().__init__("WebChat", message)

    def __str__(self) -> str:
        """Expose the stable business error text to HTTP and logs."""
        return self.message


class ChatUnavailableError(RuntimeError):
    """Reject admission while the debug adapter is stopped or at capacity."""


class NewConversation(BaseModel):
    """Create one conversation with an immutable native mode and routing identity."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(
        default_factory=lambda: uuid4().hex,
        min_length=1,
        max_length=128,
        pattern=r"^[a-zA-Z0-9_-]+$",
    )
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    kind: Literal["private", "group"] = "private"

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        """Keep a derived sender distinct from the connected Bot identity."""
        if value == BOT_ID:
            reason = "对话标识不能使用机器人保留标识"
            raise ValueError(reason)
        return value

    @property
    def key(self) -> ChannelKey:
        """Derive the native destination without a separate user or group record."""
        return ChannelKey(
            platform="webchat", bot=BOT_ID, kind=self.kind, target=self.id
        )


class Conversation(NewConversation):
    """Expose one named conversation and its Messaging history identity."""

    channel_id: int
    archived: bool = False


class Rename(BaseModel):
    """Change a title without accepting routing or mode changes."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)


class Send(BaseModel):
    """Identify content, reply context and addressing for one debug submission."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    conversation_id: str = Field(min_length=1, max_length=128)
    request_id: UUID
    text: str = Field(default="", max_length=65536)
    attachments: tuple[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], ...] = Field(
        default=(), max_length=10
    )
    reply_to: int | None = Field(default=None, strict=True, ge=1, le=MAX_CURSOR)
    to_me: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_content(self) -> Send:
        """Require at least one text or attachment input."""
        if not self.text and not self.attachments:
            reason = "消息不能为空"
            raise ValueError(reason)
        return self


class Sent(BaseModel):
    """Separate durable input recording from native dispatch completion."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    message: Message
    status: DispatchStatus


class Dispatch(BaseModel):
    """Return a dispatch outcome without copying its message content."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    message_id: int
    status: DispatchStatus
