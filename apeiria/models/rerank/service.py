"""Execute one configured rerank request and settle its model ledger."""

import asyncio

import httpx
from sqlalchemy.exc import SQLAlchemyError

from apeiria.db import DatabaseError
from apeiria.models.generation.settlement import settle_calculation
from apeiria.models.ledger.records import Records
from apeiria.models.protocols.rerank import cohere_v2
from apeiria.models.types import (
    ModelCancelled,
    ModelError,
    RecordError,
    RerankRequest,
    RerankResult,
    Usage,
)


async def run_rerank(
    records: Records,
    request: RerankRequest,
    upstream_model: str,
    endpoint: str,
    key: str | None,
    config_hash: str,
) -> RerankResult:
    """Persist intent, execute one provider request and settle its outcome."""
    usage = Usage(
        input_items=len(request.candidates),
        input_characters=len(request.query)
        + sum(len(candidate) for candidate in request.candidates),
        candidates=len(request.candidates),
    )
    try:
        call_id = await records.begin(request, upstream_model, config_hash)
    except SQLAlchemyError, DatabaseError:
        message = "Rerank 调用意图无法保存，未启动远端请求"
        raise ModelError("record_unavailable", message) from None
    attempt = None
    try:
        attempt = await records.attempt(call_id, 1)
        data = await cohere_v2(endpoint, key, upstream_model, request)
        await records.settle(attempt.id, "complete", attempt=True, usage=data.usage)
        await records.settle(call_id, "complete", usage=data.usage)
    except RecordError:
        raise
    except asyncio.CancelledError:
        await settle_calculation(
            records,
            call_id,
            attempt,
            "cancelled",
            usage,
            error_code="cancelled",
        )
        raise ModelCancelled(call_id) from None
    except TimeoutError:
        await settle_calculation(
            records,
            call_id,
            attempt,
            "failed",
            usage,
            error_code="deadline",
        )
        message = "Rerank Provider 请求达到整次期限；结果按未知处理"
        raise ModelError("deadline", message, call_id=call_id) from None
    except ModelError as exc:
        await settle_calculation(
            records,
            call_id,
            attempt,
            "failed",
            usage,
            error_code=exc.code,
        )
        exc.call_id = call_id
        raise
    except httpx.HTTPError:
        await settle_calculation(
            records,
            call_id,
            attempt,
            "failed",
            usage,
            error_code="unavailable",
        )
        message = "Rerank Provider 连接失败；本次请求未重试"
        raise ModelError("unavailable", message, call_id=call_id) from None
    except SQLAlchemyError, DatabaseError:
        raise RecordError(call_id) from None
    except Exception:
        await settle_calculation(
            records,
            call_id,
            attempt,
            "failed",
            usage,
            error_code="internal",
        )
        raise
    return RerankResult(
        **data.model_dump(mode="python"),
        call_id=call_id,
    )
