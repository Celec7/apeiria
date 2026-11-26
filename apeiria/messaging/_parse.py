"""Validate persisted closed sets into their declared value types."""

from pydantic import TypeAdapter

from apeiria.messaging.types import (
    ChannelKind,
    Direction,
    InteractionKind,
    InteractionOperation,
    InteractionSource,
    RecallKind,
    SenderKind,
)

CHANNEL_KIND = TypeAdapter(ChannelKind)
DIRECTION = TypeAdapter(Direction)
SENDER_KIND = TypeAdapter(SenderKind)
INTERACTION_KIND = TypeAdapter(InteractionKind)
INTERACTION_OPERATION = TypeAdapter(InteractionOperation)
INTERACTION_SOURCE = TypeAdapter(InteractionSource)
RECALL_KIND = TypeAdapter(RecallKind)
