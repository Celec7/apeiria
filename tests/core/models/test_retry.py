"""Verify model catalog, protocols, retry, ledger and settings."""

import asyncio
import json

import pytest
from sqlalchemy import select

from apeiria.db.models import ModelAttemptRow, ModelCallRow
from apeiria.models import (
    GenerationDelta,
    ModelRef,
    RerankSettings,
)
from apeiria.models.types import RerankRequest
from tests.core.models.support import call as _call
from tests.support.model_service import request, service
from tests.support.models import Reply, answer, chunk
from tests.support.models import endpoint as endpoint


@pytest.mark.slow
async def test_retry_timeout_cancel_settlement(tmp_path, endpoint) -> None:
    """Create two attempts but one call for an explicit rate limit."""
    url, replies, requests, _ = endpoint
    replies.append(
        Reply(
            b'{"error":{"code":"rate_limit_exceeded"}}',
            status=429,
            headers={"Retry-After": "0"},
        )
    )
    replies.append(Reply(answer()))
    async with service(tmp_path, url) as (models, database):
        result = await models.generate(request())
        assert len(requests) == 2
        async with database.gate.read() as session:
            rows = list(
                await session.scalars(
                    select(ModelAttemptRow).order_by(ModelAttemptRow.number)
                )
            )
            assert [row.status for row in rows] == ["failed", "complete"]
            assert len(list(await session.scalars(select(ModelCallRow)))) == 1
        assert (await _call(models, result.call_id)).status == "complete"


@pytest.mark.slow
async def test_early_stream_exit_closes_upstream_and_settles_cancelled(
    tmp_path, endpoint
) -> None:
    """Close the provider stream and settle cancellation when the consumer exits."""
    import json

    url, replies, requests, disconnected = endpoint
    replies.append(
        Reply(
            b"data: " + json.dumps(chunk({"content": "partial"})).encode() + b"\n\n",
            stalled=True,
        )
    )
    async with service(tmp_path, url) as (models, database):
        async with models.stream(request()) as events:
            event = await anext(events)
            assert isinstance(event, GenerationDelta)
        await asyncio.wait_for(disconnected.wait(), 2)
        assert len(requests) == 1
        async with database.gate.read() as session:
            call = await session.scalar(select(ModelCallRow))
            attempt = await session.scalar(select(ModelAttemptRow))
            assert call is not None and call.status == "cancelled"
            assert attempt is not None and attempt.status == "cancelled"


@pytest.mark.slow
async def test_rerank_settles_selected_endpoint_and_ranked_indices(
    tmp_path, endpoint
) -> None:
    """Use the configured rerank endpoint and persist the ranked result."""
    url, replies, requests, _ = endpoint
    rerank_url = url.replace("/v1/", "/v2/rerank")
    async with service(
        tmp_path,
        url,
        supplier_options={"rerank_endpoint": rerank_url},
        rerank=RerankSettings(
            enabled=True, model=ModelRef(supplier="local", model="selected")
        ),
    ) as (models, _database):
        replies.append(
            Reply(
                body=json.dumps(
                    {
                        "id": "rerank-request",
                        "results": [
                            {"index": 1, "relevance_score": 0.9},
                            {"index": 0, "relevance_score": 0.2},
                        ],
                        "meta": {"billed_units": {"search_units": 1}},
                    }
                ).encode(),
                headers={"Content-Type": "application/json"},
            )
        )
        result = await models.rerank(
            RerankRequest(
                model=ModelRef(supplier="local", model="selected"),
                query="which message resolved the issue?",
                candidates=("The issue is open.", "The issue is fixed."),
                top_n=2,
                caller="apeiria.retrieval",
                purpose="history_search",
            )
        )
        assert result.items[0].index == 1
        assert result.call_id
        assert result.usage.rerank_units == 1
        assert requests.paths == ["/v2/rerank"]
        assert requests[0] == {
            "model": "fixture",
            "query": "which message resolved the issue?",
            "documents": ["The issue is open.", "The issue is fixed."],
            "top_n": 2,
            "return_documents": False,
        }
        call = await _call(models, result.call_id)
        assert call is not None and call.status == "complete"
        assert call.usage.input_items == 2
