"""Expose persisted WebChat input as a native NoneBot message event."""

from nonebot.adapters import Event as BaseEvent
from pydantic import Field, model_validator

from apeiria.messaging import ChannelKey, MessageRef
from apeiria.webchat.message import Message


class Event(BaseEvent):
    """Carry one committed input into native rules, matchers and dependencies."""

    message_id: int
    channel_id: int
    channel: ChannelKey
    messaging_ref: MessageRef | None = None
    self_id: str
    time: int
    message: Message
    original_message: Message = Field(default_factory=Message)
    to_me: bool = False
    reply_to: str | None = None
    reply_message: Message | None = None

    @model_validator(mode="after")
    def preserve_original(self) -> Event:
        """Keep original parts separate from the mutable native command input."""
        if not self.original_message:
            self.original_message = self.message.copy()
        return self

    @property
    def user_id(self) -> str:
        """Derive the native peer or sender directly from the conversation route."""
        return self.channel.target

    @property
    def messaging_channel(self) -> ChannelKey:
        """Expose the persisted destination for Messaging's ingress association."""
        return self.channel

    @property
    def group_id(self) -> str | None:
        """Return the conversation destination for group-mode events."""
        return self.channel.target if self.channel.kind == "group" else None

    @property
    def message_type(self) -> str:
        """Expose the current scene without copying a second conversation value."""
        return self.channel.kind

    def get_type(self) -> str:
        """Return the native message category."""
        return "message"

    def get_event_name(self) -> str:
        """Name the message's conversation type."""
        return f"message.{self.channel.kind}"

    def get_event_description(self) -> str:
        """Describe the stable input identity without logging its content."""
        return f"WebChat message {self.message_id} from {self.user_id}"

    def get_user_id(self) -> str:
        """Return the derived conversation sender used by native permissions."""
        return self.user_id

    def get_session_id(self) -> str:
        """Keep native Matcher state scoped to one immutable conversation."""
        return f"webchat:{self.channel.kind}:{self.channel.target}"

    def get_message(self) -> Message:
        """Return the mutable native message used by command processing."""
        return self.message

    def is_tome(self) -> bool:
        """Recognize private input, explicit mentions and replies to the bot."""
        return (
            self.channel.kind == "private"
            or self.to_me
            or any(
                part.type == "at" and part.data.get("id") == self.self_id
                for part in self.original_message
            )
        )
