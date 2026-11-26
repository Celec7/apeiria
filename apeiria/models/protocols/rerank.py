"""Translate the Cohere v2-compatible rerank endpoint into Models values."""

import asyncio
from typing import NoReturn

import httpx
from pydantic import ValidationError

from apeiria.models.types import (
    ModelError,
    RerankData,
    RerankItem,
    RerankRequest,
    Usage,
)

HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_RATE_LIMITED = 429
HTTP_BAD_REQUEST = 400
HTTP_SERVER_ERROR = 500


async def cohere_v2(
    endpoint: str,
    key: str | None,
    model: str,
    request: RerankRequest,
) -> RerankData:
    """Call one Cohere v2-compatible endpoint and validate ranked indices.

    Args:
        endpoint: Explicit supplier endpoint captured at request admission.
        key: Resolved supplier credential, if the endpoint requires authentication.
        model: Upstream model name captured from the selected supplier model.
        request: Bounded public rerank request.

    Returns:
        Ranked candidate indices and any reported search units.

    Raises:
        ModelError: If the provider rejects the request or returns invalid data.
        httpx.HTTPError: If the network request fails before a response is received.
    """
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with asyncio.timeout(request.timeout):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(request.timeout), follow_redirects=False
        ) as client:
            response = await client.post(
                endpoint,
                headers=headers,
                json={
                    "model": model,
                    "query": request.query,
                    "documents": request.candidates,
                    "top_n": request.top_n,
                    "return_documents": False,
                },
            )
    if response.status_code in {HTTP_UNAUTHORIZED, HTTP_FORBIDDEN}:
        raise ModelError("credentials", "Rerank Provider 拒绝凭据")
    if response.status_code == HTTP_RATE_LIMITED:
        raise ModelError("rate_limited", "Rerank Provider 限流；本次请求未重试")
    if response.status_code >= HTTP_SERVER_ERROR:
        raise ModelError("unavailable", "Rerank Provider 暂不可用；本次请求未重试")
    if response.status_code >= HTTP_BAD_REQUEST:
        raise ModelError("invalid_request", "Rerank Provider 拒绝了请求")
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise ModelError("invalid_response", "Rerank Provider 返回了无效结果")
    raw_items = payload.get("results")
    if not isinstance(raw_items, list) or not all(
        isinstance(item, dict) for item in raw_items
    ):
        raise ModelError("invalid_response", "Rerank Provider 返回了无效结果")
    meta = payload.get("meta")
    billed = meta.get("billed_units", {}) if isinstance(meta, dict) else {}
    units = billed.get("search_units") if isinstance(billed, dict) else None
    usage = Usage(
        input_items=len(request.candidates),
        input_characters=len(request.query)
        + sum(len(candidate) for candidate in request.candidates),
        candidates=len(request.candidates),
        rerank_units=units,
    )
    try:
        return RerankData(
            items=tuple(
                RerankItem(index=item["index"], score=item["relevance_score"])
                for item in raw_items
            ),
            candidate_count=len(request.candidates),
            usage=usage,
            request_id=payload.get("id"),
        )
    except KeyError, TypeError, ValidationError:
        return _invalid_response()


def _invalid_response() -> NoReturn:
    """Raise a stable error outside data-validation exception handlers."""
    raise ModelError("invalid_response", "Rerank Provider 返回了无效结果")
