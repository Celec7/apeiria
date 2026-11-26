"""Expose conversation management and native WebChat adapter types."""

from apeiria.webchat.adapter import Adapter
from apeiria.webchat.bot import Bot
from apeiria.webchat.chat import Chat
from apeiria.webchat.event import Event
from apeiria.webchat.message import Message, MessageSegment
from apeiria.webchat.types import (
    ChatError,
    ChatUnavailableError,
    Conversation,
    Dispatch,
    NewConversation,
    Rename,
    Send,
    Sent,
)

__all__ = [
    "Adapter",
    "Bot",
    "Chat",
    "ChatError",
    "ChatUnavailableError",
    "Conversation",
    "Dispatch",
    "Event",
    "Message",
    "MessageSegment",
    "NewConversation",
    "Rename",
    "Send",
    "Sent",
]
