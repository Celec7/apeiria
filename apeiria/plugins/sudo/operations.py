"""Reserve each sudo operation before NoneBot can produce native effects."""

import asyncio
import hashlib
import json
import time
from typing import Literal

import nonebot
from nonebot.log import logger
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from apeiria.db import DatabaseError, DbWriteGate
from apeiria.db.models import SudoOperationRow
from apeiria.messaging import MessageError, MessageRef
from apeiria.messaging.native.dispatch import DispatchObservation, available
from apeiria.messaging.types import ChannelKey

from .bridge import dispatch_message
from .resolve import Prepared

DISPATCH_TIMEOUT = 30.0


class Approval(BaseModel):
    """Link an Agent's approved tool call and confirmed notice to its operation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    call_id: str
    review_ref: str
    notice: MessageRef


class Result(BaseModel):
    """Describe observed native processing separately from platform success."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    operation_id: str
    status: Literal["returned", "no_match", "unknown"]
    observation: DispatchObservation | None = None


class _Request(BaseModel):
    """Preserve actual and simulated authority separately in the operation log."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: MessageRef
    caller: str
    actor: str
    origin: ChannelKey
    target: ChannelKey
    message_digest: str
    approval: Approval | None = None


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


class Operations:
    """Own shared operation claims and observations independently of Harness Runs."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind the application's serialized write gate."""
        self._gate = gate

    async def recover(self) -> None:
        """Settle abandoned claims as uncertain before accepting new requests."""
        async with self._gate.write() as session:
            await session.execute(
                update(SudoOperationRow)
                .where(SudoOperationRow.status == "dispatching")
                .values(status="unknown")
            )

    async def execute(
        self, prepared: Prepared, *, approval: Approval | None = None
    ) -> Result:
        """Persist one claim before dispatch and retain the native observation."""
        if (
            not available()
            or nonebot.get_bots().get(prepared.bot.self_id) is not prepared.bot
        ):
            reason = "sudo 分发不可用"
            raise MessageError(reason)
        request = _Request(
            source=prepared.source.ref,
            caller=str(prepared.caller),
            actor=str(prepared.actor),
            origin=prepared.source.channel,
            target=ChannelKey.model_validate(
                prepared.target_channel.model_dump(exclude={"id", "last_seq"})
            ),
            message_digest=_digest(prepared.message.dump(media_save_dir=False)),
            approval=approval,
        )
        operation_id = _digest(
            ("agent", approval.run_id, approval.call_id)
            if approval is not None
            else ("human", request.source.id)
        )
        effect = _digest(
            (request.actor, request.target.model_dump(), request.message_digest)
        )
        try:
            await self._claim(operation_id, effect, request)
        except (DatabaseError, SQLAlchemyError) as exc:
            logger.exception(
                "Could not claim sudo operation {}; no dispatch", operation_id
            )
            reason = "sudo 操作记录不可用，未执行"
            raise MessageError(reason) from exc
        observed = None
        status: Literal["returned", "no_match", "unknown"] = "unknown"
        try:
            async with asyncio.timeout(DISPATCH_TIMEOUT):
                observed = await dispatch_message(prepared, f"sudo:{operation_id}")
        except asyncio.CancelledError:
            await self._record(operation_id, "unknown", None)
            raise
        except TimeoutError:
            logger.warning(
                "Sudo operation {} exceeded its dispatch deadline", operation_id
            )
        except Exception:  # noqa: BLE001 - the admitted native operation may have effects.
            logger.exception(
                "Sudo dispatch failed for {}; effect unknown", operation_id
            )
        if observed is not None and not (
            observed.failed
            or observed.limited
            or observed.background
            or observed.registrations
        ):
            status = "returned" if observed.completed else "no_match"
        if not await self._record(operation_id, status, observed):
            status = "unknown"
        return Result(operation_id=operation_id, status=status, observation=observed)

    async def _claim(self, operation_id: str, effect: str, request: _Request) -> None:
        async with self._gate.write() as session:
            if await session.get(SudoOperationRow, operation_id) is not None:
                reason = "本次 sudo 请求已受理"
                raise MessageError(reason)
            if await session.scalar(
                select(SudoOperationRow.id)
                .where(
                    SudoOperationRow.effect == effect,
                    SudoOperationRow.status.in_(("dispatching", "unknown")),
                )
                .limit(1)
            ):
                reason = "相同 sudo 操作的效果未确认"
                raise MessageError(reason)
            session.add(
                SudoOperationRow(
                    id=operation_id,
                    effect=effect,
                    status="dispatching",
                    request=request.model_dump(mode="json"),
                    created_at_ms=time.time_ns() // 1_000_000,
                )
            )

    async def _record(
        self,
        operation_id: str,
        status: Literal["returned", "no_match", "unknown"],
        observed: DispatchObservation | None,
    ) -> bool:
        """Keep the claim as a duplicate fence if settlement cannot be committed."""
        try:
            async with self._gate.write() as session:
                row = await session.get(SudoOperationRow, operation_id)
                if row is None or row.status != "dispatching":
                    logger.error(
                        "Sudo claim {} is unavailable for settlement", operation_id
                    )
                    return False
                row.status = status
                row.observation = (
                    observed.model_dump(mode="json") if observed is not None else None
                )
        except DatabaseError, SQLAlchemyError:
            logger.exception(
                "Could not settle sudo operation {} with {}; "
                "verify the effect before retrying",
                operation_id,
                status,
            )
            return False
        return True


_operations: Operations | None = None


def bind_operations(operations: Operations) -> None:
    """Bind the operation owner after native extension loading."""
    global _operations  # noqa: PLW0603 - application-owned plugin binding.
    _operations = operations


def get_operations() -> Operations:
    """Read the bound operation owner without creating storage."""
    if _operations is None:
        reason = "sudo 操作记录不可用"
        raise MessageError(reason)
    return _operations
