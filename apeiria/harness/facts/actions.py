"""Persist outbound intent and delivery observations."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from sqlalchemy import select

from apeiria.db.models import AIEventRow
from apeiria.harness.facts.eventlog import decode
from apeiria.harness.facts.materials import put
from apeiria.harness.types import (
    DeliveryObserved,
    Fact,
    HarnessError,
    OutboundRequested,
    StepStarted,
)
from apeiria.messaging import (
    FormattedMarkdown,
    MessageDraft,
    MessageRef,
)

if TYPE_CHECKING:
    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from apeiria.db import DbWriteGate


class ActionFacts:
    """Persist outbound intent and delivery observations."""

    def __init__(
        self,
        gate: DbWriteGate,
        append: Callable[[AsyncSession, str, str, Fact], Awaitable[None]],
    ) -> None:
        """Bind the write gate and publication callback."""
        self._gate = gate
        self._append = append

    async def request_outbound(
        self,
        step: StepStarted,
        call_id: str,
        message: MessageDraft | FormattedMarkdown | str,
    ) -> OutboundRequested:
        """Persist send intent, refusing to blindly repeat an unresolved payload."""
        if isinstance(message, str):
            payload = cast("dict[str, JsonValue]", {"text": message})
            fingerprint = hashlib.sha256(message.encode()).hexdigest()
            format_ = "outbound.text"
        else:
            payload = cast("dict[str, JsonValue]", message.model_dump(mode="json"))
            encoded = json.dumps(
                payload, sort_keys=True, ensure_ascii=False, allow_nan=False
            ).encode()
            fingerprint = hashlib.sha256(encoded).hexdigest()
            format_ = (
                "outbound.markdown"
                if isinstance(message, FormattedMarkdown)
                else "outbound.expression"
            )
        async with self._gate.write() as session:
            events = [
                decode(row)
                for row in await session.scalars(
                    select(AIEventRow)
                    .where(AIEventRow.run_id == step.run_id)
                    .order_by(AIEventRow.id)
                )
            ]
            observations = {
                event.fact.outbound_id: event.fact.status
                for event in events
                if isinstance(event.fact, DeliveryObserved)
            }
            for event in events:
                previous = event.fact
                if (
                    isinstance(previous, OutboundRequested)
                    and previous.fingerprint == fingerprint
                    and observations.get(previous.outbound_id) not in {"sent", "failed"}
                ):
                    reason = "相同内容已有未确认的投递，请先核对平台结果"
                    raise HarnessError(reason)
            reference = await put(session, step.run_id, format_, payload)
            fact = OutboundRequested(
                run_id=step.run_id,
                step_id=step.step_id,
                call_id=call_id,
                outbound_id=uuid4().hex,
                content_ref=reference,
                fingerprint=fingerprint,
            )
            await self._append(
                session, step.run_id, f"outbound:{fact.outbound_id}:intent", fact
            )
            return fact

    async def observe_delivery(
        self,
        outbound: OutboundRequested,
        status: Literal["sent", "failed", "unknown"],
        *,
        messages: tuple[MessageRef, ...] = (),
        code: str | None = None,
    ) -> None:
        """Retain platform evidence, including late resolution after run termination."""
        fact = DeliveryObserved(
            run_id=outbound.run_id,
            step_id=outbound.step_id,
            call_id=outbound.call_id,
            outbound_id=outbound.outbound_id,
            status=status,
            messages=messages,
            code=code,
        )
        key = hashlib.sha256(fact.model_dump_json().encode()).hexdigest()
        async with self._gate.write() as session:
            await self._append(session, fact.run_id, f"delivery:{key}", fact)
