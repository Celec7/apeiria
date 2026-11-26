"""Normalize SDK failures before they cross the supplier boundary."""

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http import HTTPStatus

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError

from apeiria.models.types import ModelError


class RateLimitedError(ModelError):
    """Retain only a temporary rejection's safe minimum retry delay."""

    def __init__(self, wait: float | None) -> None:
        """Describe an explicit temporary rejection without the raw error body."""
        super().__init__("rate_limit", "模型服务暂时限流")
        self.wait = wait


def retry_after(value: str | None) -> float | None:
    """Interpret a server's minimum wait without shortening valid instructions."""
    if value is None:
        return None
    try:
        wait = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            wait = max(0, (date - datetime.now(UTC)).total_seconds())
        except ValueError, TypeError, OverflowError:
            return None
    return wait if math.isfinite(wait) and wait >= 0 else None


def model_error(error: APIError, call_id: str) -> ModelError:
    """Map SDK exceptions to stable categories without retaining unsafe details."""
    if isinstance(error, APITimeoutError):
        return ModelError("timeout", "模型请求超时，未自动重试", call_id=call_id)
    if isinstance(error, APIConnectionError):
        return ModelError("connection", "模型连接中断，未自动重试", call_id=call_id)
    if isinstance(error, APIStatusError):
        return status_error(
            error.status_code, error.code, error.response.headers, call_id
        )
    return stream_error(call_id)


def status_error(
    status: int, code: str | None, headers: Mapping[str, str], call_id: str
) -> ModelError:
    """Map an HTTP rejection shared by supported SDKs to a safe category."""
    if status == HTTPStatus.TOO_MANY_REQUESTS and code in {
        None,
        "rate_limit_exceeded",
        "rate_limit_error",
    }:
        return RateLimitedError(retry_after(headers.get("retry-after")))
    category = (
        "authentication"
        if status in {401, 403}
        else "quota"
        if code in {"insufficient_quota", "billing_hard_limit_reached"}
        else "supplier_error"
    )
    return ModelError(
        category,
        "模型服务拒绝请求，请检查连接、权限或配额",
        call_id=call_id,
    )


def stream_error(call_id: str) -> ModelError:
    """Create a safe fallback for protocol errors without a stable category."""
    return ModelError(
        "supplier_error",
        "模型服务返回了流错误，部分输出不能作为完整结果执行",
        call_id=call_id,
    )
