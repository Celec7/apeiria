"""Settle failed model calculations without replaying or hiding record errors."""

from sqlalchemy.exc import SQLAlchemyError

from apeiria.db import DatabaseError
from apeiria.models.ledger.records import AttemptStart, Records, Status
from apeiria.models.types import RecordError, Usage


async def settle_calculation(
    records: Records,
    call_id: str,
    attempt: AttemptStart | None,
    status: Status,
    usage: Usage,
    *,
    error_code: str,
) -> None:
    """Settle a failed calculation without replaying or hiding record failure."""
    try:
        if attempt is not None:
            await records.settle(
                attempt.id,
                status,
                attempt=True,
                usage=usage,
                error_code=error_code,
            )
        await records.settle(call_id, status, usage=usage, error_code=error_code)
    except SQLAlchemyError, DatabaseError:
        raise RecordError(call_id) from None
