"""Persist deduplicated message facts inside one write transaction."""

import time

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    MessageAttachmentRow,
    MessageObservationRow,
    MessageRecallRow,
    MessageRow,
)
from apeiria.messaging.messages.directory import _ensure_channel
from apeiria.messaging.messages.media import attachment_refs
from apeiria.messaging.messages.queries import _message
from apeiria.messaging.types import (
    MessageClearedError,
    MessageConflictError,
    MessageError,
    NewMessage,
    Recorded,
)

__all__ = ["record"]


async def record(gate: DbWriteGate, message: NewMessage) -> Recorded:
    """Commit deduplication, sequence assignment and the message atomically."""
    async with gate.write() as session:
        channel = await _ensure_channel(session, message.channel)
        row = None
        if message.external_id is not None:
            row = await session.scalar(
                select(MessageRow).where(
                    MessageRow.channel_id == channel.id,
                    MessageRow.direction == message.direction,
                    MessageRow.external_id == message.external_id,
                )
            )
        await _verify_cause(session, message, row)
        created = row is None
        if row is not None:
            _check_duplicate(row, message)
            if row.origin.get("kind", "unknown") == "unknown":
                row.origin = message.origin.model_dump(mode="json")
            if row.caused_by is None and message.caused_by is not None:
                row.caused_by = message.caused_by.model_dump(mode="json")
        else:
            row = MessageRow(
                channel_id=channel.id,
                seq=channel.next_seq,
                direction=message.direction,
                sender=message.sender,
                sender_kind=message.sender_kind,
                sender_bot_confirmed=message.sender_bot_confirmed,
                sender_name=message.sender_name,
                sender_nickname=message.sender_nickname,
                sender_avatar=message.sender_avatar,
                platform_role=message.platform_role,
                sender_title=message.sender_title,
                recipient=message.recipient.model_dump(mode="json")
                if message.recipient is not None
                else None,
                origin=message.origin.model_dump(mode="json"),
                caused_by=message.caused_by.model_dump(mode="json")
                if message.caused_by is not None
                else None,
                sent_at_ms=message.sent_at_ms,
                reply_to=message.reply_to,
                text=message.text,
                external_id=message.external_id,
                segments=[part.model_dump(mode="json") for part in message.segments],
                created_at_ms=time.time_ns() // 1_000_000,
            )
            channel.next_seq += 1
            session.add(row)
            await session.flush()
        if created:
            refs = attachment_refs(message.segments)
            if refs:
                await session.execute(
                    sqlite_insert(MessageAttachmentRow)
                    .values(
                        [{"message_id": row.id, "ref_id": ref} for ref in sorted(refs)]
                    )
                    .on_conflict_do_nothing(index_elements=["message_id", "ref_id"])
                )
        if message.observation is not None:
            observed = await session.get(
                MessageObservationRow,
                (row.id, message.observation.kind),
            )
            if observed is None:
                session.add(
                    MessageObservationRow(
                        message_id=row.id,
                        kind=message.observation.kind,
                        value=message.observation.model_dump(mode="json"),
                    )
                )
        if (
            message.external_id is not None
            and await session.scalar(
                select(MessageRecallRow.id)
                .where(
                    MessageRecallRow.channel_id == channel.id,
                    MessageRecallRow.external_id == message.external_id,
                )
                .limit(1)
            )
            is not None
        ):
            row.recalled = True
        return Recorded(message=_message(row, channel), created=created)


async def _verify_cause(
    session: AsyncSession, message: NewMessage, existing: MessageRow | None
) -> None:
    """Validate a detached cause without requiring its content to remain available."""
    reference = message.caused_by
    if reference is None:
        return
    row = await session.get(MessageRow, reference.id)
    if row is None or (row.channel_id, row.seq) != (
        reference.channel_id,
        reference.seq,
    ):
        raise MessageError("消息因果来源引用不存在或身份不一致")
    if existing is not None and reference.id >= existing.id:
        raise MessageConflictError("消息因果来源不能指向自身或后续消息")


def _check_duplicate(row: MessageRow, message: NewMessage) -> None:
    """Reject an external identity reused for different message content or sender."""
    if row.cleared:
        raise MessageClearedError(
            "该消息历史已清理，原标识不会重新写入或派发；请核对已有分发状态"
        )
    if (
        (
            row.caused_by is not None
            and message.caused_by is not None
            and row.caused_by != message.caused_by.model_dump(mode="json")
        )
        or row.text != message.text
        or row.sender != message.sender
        or row.sender_bot_confirmed != message.sender_bot_confirmed
        or row.segments != [part.model_dump(mode="json") for part in message.segments]
    ):
        reason = "消息标识已存在，但内容或发送者不同"
        raise MessageConflictError(reason)
    if (
        (
            "unknown" not in {row.sender_kind, message.sender_kind}
            and row.sender_kind != message.sender_kind
        )
        or (
            row.recipient is not None
            and message.recipient is not None
            and (row.recipient["id"], row.recipient["kind"])
            != (message.recipient.id, message.recipient.kind)
        )
        or (
            row.origin.get("kind", "unknown") != "unknown"
            and message.origin.kind != "unknown"
            and row.origin.get("kind") != message.origin.kind
        )
    ):
        reason = "消息标识已存在，但身份或内容来源不同"
        raise MessageConflictError(reason)
