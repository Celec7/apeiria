"""Construct detached facts from native messages at observation boundaries."""

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Any, override

from pydantic import TypeAdapter

from apeiria.messaging.context import current_source
from apeiria.messaging.native.observation import Encoder
from apeiria.messaging.origin import current_origin
from apeiria.messaging.types import (
    ChannelKey,
    Identity,
    NewMessage,
    Observation,
    Origin,
    Segment,
)

if TYPE_CHECKING:
    from nonebot.adapters import Message as NativeMessage
    from nonebot_plugin_uninfo import Scene

__all__ = ["outgoing"]

PARTS = TypeAdapter(tuple[Segment, ...])


@dataclass(frozen=True)
class Details:
    """Supplement generic event extraction with explicit protocol-specific facts."""

    scene: Scene | None = None
    sender_name: str | None = None
    sender_nickname: str | None = None
    sender_avatar: str | None = None
    platform_role: str | None = None
    sender_title: str | None = None
    sender_bot_confirmed: bool = False
    recipient: Identity | None = None
    sent_at_ms: int | None = None
    reply_to: str | None = None
    segments: tuple[Segment, ...] | None = None
    observation: Observation | None = None


class _PartsEncoder(Encoder):
    """Keep received binary equality without embedding file bodies in message JSON."""

    @override
    def default(self, o: Any) -> Any:
        """Describe omitted bytes without changing the raw snapshot policy."""
        if isinstance(o, (bytes, bytearray)):
            return {
                "omitted": "binary",
                "size": len(o),
                "sha256": sha256(o).hexdigest(),
            }
        return super().default(o)


def parts(message: NativeMessage) -> tuple[Segment, ...]:
    """Detach native segment data without exporting or downloading media."""
    return PARTS.validate_json(json.dumps(message, cls=_PartsEncoder, allow_nan=False))


def incoming(  # noqa: PLR0913 - explicit boundary facts preserve protocol ownership.
    channel: ChannelKey,
    message: NativeMessage,
    sender: Identity,
    recipient: Identity,
    *,
    self_id: str,
    external_id: str | None,
    observation: Observation,
    sender_nickname: str | None = None,
    sender_avatar: str | None = None,
    platform_role: str | None = None,
    sender_title: str | None = None,
    sender_bot_confirmed: bool = False,
    sent_at_ms: int | None = None,
    reply_to: str | None = None,
    segments: tuple[Segment, ...] | None = None,
) -> NewMessage:
    """Observe physical direction without attributing platform users to humans."""
    own = sender.id == self_id
    return NewMessage(
        channel=channel,
        direction="out" if own else "in",
        sender=sender.id,
        sender_kind="bot" if own else "user",
        sender_bot_confirmed=own or sender_bot_confirmed,
        sender_name=sender.name,
        sender_nickname=sender_nickname,
        sender_avatar=sender_avatar,
        platform_role=platform_role,
        sender_title=sender_title,
        recipient=recipient,
        origin=Origin(),
        text=message.extract_plain_text(),
        segments=parts(message) if segments is None else segments,
        external_id=external_id,
        sent_at_ms=sent_at_ms,
        reply_to=reply_to,
        observation=observation,
    )


def outgoing(  # noqa: PLR0913 - explicit boundary facts preserve protocol ownership.
    channel: ChannelKey,
    text: str,
    sender: Identity,
    recipient: Identity,
    *,
    external_id: str | None = None,
    observation: Observation,
    sent_at_ms: int | None = None,
    reply_to: str | None = None,
    segments: tuple[Segment, ...] = (),
) -> NewMessage:
    """Construct detached outbound facts under the current producer context.

    The caller owns confirmation of remote sends or the local send transaction.
    This function does not send, persist, export or fetch message content.
    """
    return NewMessage(
        channel=channel,
        direction="out",
        sender=sender.id,
        sender_kind="bot",
        sender_bot_confirmed=True,
        sender_name=sender.name,
        recipient=recipient,
        origin=current_origin(),
        caused_by=current_source(),
        text=text,
        segments=segments,
        external_id=external_id,
        sent_at_ms=sent_at_ms,
        reply_to=reply_to,
        observation=observation,
    )
