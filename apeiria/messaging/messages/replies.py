"""Resolve explicit reply edges and bounded reply graphs."""

from typing import Literal

from sqlalchemy import select

from apeiria.db import DbWriteGate
from apeiria.db.models import ChannelRow, MessageRow
from apeiria.messaging.traits import reply
from apeiria.messaging.types import (
    MAX_CURSOR,
    Message,
    MessageError,
    MessageRef,
    ReplyChain,
    ReplyChainNode,
    ReplyThread,
)

from . import queries

MAX_REPLY_THREAD = 64
MAX_REPLY_CHAIN = 8


async def quoted(gate: DbWriteGate, reference: MessageRef) -> Message | None:
    """Resolve one explicit same-conversation quote without guessing identity.

    The source must remain valid. Missing, ambiguous, cleared or recalled
    targets return None; a quote never grants access to another conversation.
    """
    source = await queries.resolve(gate, reference)
    target, state, _ = await _reply_target(gate, source)
    return target if state == "resolved" else None


async def reply_chain(
    gate: DbWriteGate, reference: MessageRef, *, max_depth: int = 3
) -> ReplyChain:
    """Trace explicit reply ancestors with bounded, honest unavailable nodes."""
    if not 1 <= max_depth <= MAX_REPLY_CHAIN:
        reason = "回复因果链深度无效"
        raise MessageError(reason)
    current = await queries.resolve(gate, reference)
    seen = {current.id}
    nodes: list[ReplyChainNode] = []
    complete = True
    for index in range(max_depth):
        parent, state, target = await _reply_target(gate, current)
        if state == "none":
            break
        nodes.append(
            ReplyChainNode(
                reference=parent.ref if parent is not None else None,
                target=target or "",
                state=state,
            )
        )
        if parent is None or state != "resolved" or parent.id in seen:
            complete = False
            break
        seen.add(parent.id)
        current = parent
        if index == max_depth - 1:
            projection = reply(current)
            complete = (
                projection.state == "complete"
                and projection.value is None
                and current.reply_to is None
            )
    return ReplyChain(ancestors=tuple(reversed(nodes)), complete=complete)


async def _reply_target(  # noqa: C901, PLR0911 - exits preserve distinct link states.
    gate: DbWriteGate, source: Message
) -> tuple[
    Message | None,
    Literal[
        "none", "resolved", "recalled", "cleared", "missing", "ambiguous", "unknown"
    ],
    str | None,
]:
    """Resolve one native edge and classify unavailable targets without guessing."""
    projection = reply(source)
    target = projection.value
    if projection.state != "complete":
        return None, "unknown", source.reply_to
    if target is None:
        return None, "none", None
    if target.channel != source.channel:
        return None, "unknown", target.target
    if target.namespace == "platform":
        condition = MessageRow.external_id == target.target
    else:
        if (
            not target.target.isascii()
            or not target.target.isdecimal()
            or len(target.target) > len(str(MAX_CURSOR))
            or not 1 <= int(target.target) <= MAX_CURSOR
        ):
            return None, "unknown", target.target
        column = MessageRow.id if target.namespace == "local" else MessageRow.seq
        condition = column == int(target.target)
    async with gate.read() as session:
        candidates = tuple(
            await session.scalars(
                select(MessageRow.id)
                .where(MessageRow.channel_id == source.channel_id, condition)
                .limit(2)
            )
        )
    if not candidates:
        return None, "missing", target.target
    if len(candidates) > 1:
        return None, "ambiguous", target.target
    message = await queries.get(gate, candidates[0])
    if message is None:
        return None, "missing", target.target
    if message.recalled:
        return message, "recalled", target.target
    if message.cleared:
        return message, "cleared", target.target
    return message, "resolved", target.target


async def reply_thread(
    gate: DbWriteGate, reference: MessageRef, *, limit: int = 32
) -> ReplyThread:
    """Resolve a bounded tree of explicit same-conversation reply links.

    The starting source is always included. Ambiguous or unavailable links and
    results beyond ``limit`` are reported as incomplete; no relation is inferred
    from text, sender or timing.
    """
    if not 1 <= limit <= MAX_REPLY_THREAD:
        raise MessageError("回复树查询范围无效")
    seed = await queries.resolve(gate, reference)
    seen: dict[int, Message] = {seed.id: seed}
    pending = [seed]
    complete = True
    while pending:
        current = pending.pop(0)
        parent, parent_complete = await _reply_parent(gate, current)
        complete &= parent_complete
        if parent is not None and parent.id not in seen:
            if len(seen) >= limit:
                complete = False
            else:
                seen[parent.id] = parent
                pending.append(parent)

        children, children_complete = await _reply_children(
            gate, current, limit - len(seen)
        )
        complete &= children_complete
        for child in children:
            if child.id not in seen:
                seen[child.id] = child
                pending.append(child)
    ordered = tuple(sorted(seen.values(), key=lambda item: item.seq))
    return ReplyThread(
        references=tuple(message.ref for message in ordered), complete=complete
    )


async def _reply_parent(
    gate: DbWriteGate, message: Message
) -> tuple[Message | None, bool]:
    """Resolve an explicit parent and report whether its edge is knowable."""
    projection = reply(message)
    if projection.state != "complete":
        return None, False
    if projection.value is None:
        return None, True
    parent = await quoted(gate, message.ref)
    return parent, parent is not None


async def _reply_children(
    gate: DbWriteGate, message: Message, limit: int
) -> tuple[tuple[Message, ...], bool]:
    """Read and validate a bounded page of explicit child reply edges."""
    aliases = tuple(
        dict.fromkeys(
            value
            for value in (
                str(message.id),
                str(message.seq),
                message.external_id,
            )
            if value is not None
        )
    )
    if not aliases:
        return (), True
    async with gate.read() as session:
        rows = tuple(
            await session.execute(
                select(MessageRow, ChannelRow)
                .join(ChannelRow)
                .where(
                    MessageRow.channel_id == message.channel_id,
                    MessageRow.reply_to.in_(aliases),
                    MessageRow.cleared.is_(False),
                    MessageRow.recalled.is_(False),
                )
                .order_by(MessageRow.seq)
                .limit(limit + 1)
            )
        )
    complete = len(rows) <= limit
    children: list[Message] = []
    for row in rows[:limit]:
        candidate = queries._message(*row)
        parent = await quoted(gate, candidate.ref)
        if parent is None:
            complete = False
        elif parent.ref == message.ref:
            children.append(candidate)
    return tuple(children), complete
