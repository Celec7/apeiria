"""Project one admitted inbound message into its persisted source content."""

import json

from apeiria.harness.types import HarnessError
from apeiria.messaging import Message
from apeiria.models import Text, UserMessage


def _leading_text(message: Message) -> str:
    """Read only consecutive outer text parts before any nontext message part."""
    if not message.segments:
        return message.text
    parts = []
    for segment in message.segments:
        text = segment.data.get("text")
        if segment.type != "text" or not isinstance(text, str):
            break
        parts.append(text)
    return "".join(parts)


def matching_prefix(message: Message, prefixes: tuple[str, ...]) -> str | None:
    """Select the longest configured trigger at the start of persisted outer text."""
    leading = _leading_text(message).lstrip()
    text = message.text.lstrip()
    for prefix in sorted(prefixes, key=len, reverse=True):
        if leading.startswith(prefix) and text.startswith(prefix):
            return (
                prefix
                if text[len(prefix) :].strip()
                or any(segment.type != "text" for segment in message.segments)
                else None
            )
    return None


def _remove(text: str, prefix: str) -> str:
    """Remove exactly the recognized prefix while keeping all surrounding whitespace."""
    start = len(text) - len(text.lstrip())
    if not text[start:].startswith(prefix):
        raise HarnessError("输入前缀与持久来源正文不一致")
    return text[:start] + text[start + len(prefix) :]


def project(message: Message, prefix: str | None) -> UserMessage:
    """Serialize one resolved source and omit only its recorded trigger decoration."""
    value = message.model_dump(
        mode="json",
        include={
            "sender",
            "sender_kind",
            "sender_bot_confirmed",
            "origin",
            "caused_by",
            "created_at_ms",
            "text",
            "segments",
            "sender_name",
            "sender_title",
            "recipient",
            "sent_at_ms",
            "reply_to",
            "direction",
            "channel",
        },
    )
    if prefix is not None:
        leading = _leading_text(message)
        if not leading.lstrip().startswith(prefix):
            raise HarnessError("输入前缀与持久来源消息段不一致")
        value["text"] = _remove(message.text, prefix)
        start = len(leading) - len(leading.lstrip())
        end = start + len(prefix)
        offset = 0
        for segment in value["segments"]:
            if segment["type"] != "text" or not isinstance(
                segment["data"].get("text"), str
            ):
                break
            text = segment["data"]["text"]
            lower, upper = max(0, start - offset), min(len(text), end - offset)
            if lower < upper:
                segment["data"]["text"] = text[:lower] + text[upper:]
            offset += len(text)
            if offset >= end:
                break
    value["reference"] = message.ref.model_dump(mode="json")
    return UserMessage(
        content=(Text(text=json.dumps(value, ensure_ascii=False, allow_nan=False)),),
    )
