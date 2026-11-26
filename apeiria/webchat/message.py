"""Implement native NoneBot text and attachment messages for the WebChat adapter."""

from collections.abc import Iterable
from pathlib import Path

from nonebot.adapters import Message as BaseMessage
from nonebot.adapters import MessageSegment as BaseSegment


class MessageSegment(BaseSegment["Message"]):
    """Represent text, stored references or plugin-owned file material."""

    @classmethod
    def get_message_class(cls) -> type[Message]:
        """Return the matching native message container."""
        return Message

    @classmethod
    def text(cls, text: str) -> MessageSegment:
        """Construct a plain text segment."""
        return cls("text", {"text": text})

    @classmethod
    def at(cls, user_id: str) -> MessageSegment:
        """Mention a simulated user or bot without treating it as ordinary text."""
        return cls("at", {"id": user_id})

    @classmethod
    def reply(cls, message_id: str | int) -> MessageSegment:
        """Reference a persisted message identity in the current conversation."""
        return cls("reply", {"id": str(message_id)})

    @classmethod
    def image(
        cls, source: str | bytes | Path, *, name: str | None = None
    ) -> MessageSegment:
        """Reference an image identity or publish plugin-owned bytes or a local Path."""
        return cls._attachment("image", source, name)

    @classmethod
    def file(
        cls, source: str | bytes | Path, *, name: str | None = None
    ) -> MessageSegment:
        """Reference a file identity or publish plugin-owned bytes or a local Path."""
        return cls._attachment("file", source, name)

    @classmethod
    def _attachment(
        cls, kind: str, source: str | bytes | Path, name: str | None
    ) -> MessageSegment:
        """Keep native file material at the adapter boundary until send time."""
        if isinstance(source, str):
            return cls(kind, {"id": source})
        if not isinstance(source, (bytes, Path)):
            reason = "WebChat 附件需要稳定标识、bytes 或 Path"
            raise TypeError(reason)
        return cls(
            kind,
            {
                "file": source,
                "name": name or (source.name if isinstance(source, Path) else kind),
            },
        )

    def __str__(self) -> str:
        """Render readable placeholders without embedding external markup or URLs."""
        if self.is_text():
            return str(self.data["text"])
        if self.type in {"image", "file"}:
            return f"[{self.type}:{self.data.get('name', self.data.get('id', ''))}]"
        if self.type == "at":
            return f"@{self.data['id']}"
        if self.type == "reply":
            return f"[reply:{self.data['id']}]"
        reason = f"WebChat 不支持消息段: {self.type}"
        raise NotImplementedError(reason)

    def is_text(self) -> bool:
        """Return whether this segment contains plain text."""
        return self.type == "text"


class Message(BaseMessage[MessageSegment]):
    """Expose NoneBot's native operations for text and attachment segments."""

    @classmethod
    def get_segment_class(cls) -> type[MessageSegment]:
        """Return the matching native segment implementation."""
        return MessageSegment

    @staticmethod
    def _construct(msg: str) -> Iterable[MessageSegment]:
        """Keep arbitrary text literal, including platform-looking markup."""
        yield MessageSegment.text(msg)
