"""List model IDs from explicitly selected supplier connections."""

import asyncio
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx

from apeiria.models.catalog.types import (
    ModelListErrorCode,
    SupplierModel,
    SupplierModelListing,
)

if TYPE_CHECKING:
    from apeiria.models.config import SupplierConfig

_MAX_PAGE_BYTES = 4 * 1024 * 1024
_MAX_MODELS = 10_000
_MAX_PAGES = 10
_PAGE_SIZE = 1000
_MODEL_ID_LENGTH = 512
_MODEL_NAME_LENGTH = 512
_REQUEST_TIMEOUT = 30
_ANTHROPIC_VERSION = "2026-10-21"
_HTTP_OK = 200
_HTTP_MULTIPLE_CHOICES = 300
_HTTP_REDIRECT_END = 400
_HTTP_TOO_MANY_REQUESTS = 429
_ASCII_CONTROL_END = 32
_ASCII_DELETE = 127


async def list_supplier_models(
    client: httpx.AsyncClient,
    supplier: SupplierConfig,
    *,
    api_key: str | None = None,
) -> SupplierModelListing:
    """Fetch model IDs from the configured endpoint using its selected protocol.

    Args:
        client: Shared asynchronous client. Redirects are disabled per request.
        supplier: Validated endpoint and protocol configuration.
        api_key: Resolved key supplied for this request only; it is not retained.

    Returns:
        A complete list, an empty or unsupported result, or a sanitized failure.
    """
    headers = _request_headers(supplier, api_key)
    if headers is None:
        return SupplierModelListing(status="failed", error_code="invalid_credential")
    try:
        async with asyncio.timeout(_REQUEST_TIMEOUT):
            return await _list_pages(client, supplier, headers)
    except TimeoutError:
        return SupplierModelListing(status="failed", error_code="timeout")
    except httpx.TimeoutException:
        return SupplierModelListing(status="failed", error_code="timeout")
    except httpx.HTTPError:
        return SupplierModelListing(status="failed", error_code="network_error")


def _request_headers(
    supplier: SupplierConfig, api_key: str | None
) -> dict[str, str] | None:
    """Build protocol-specific credentials without transforming their value."""
    if api_key is not None:
        try:
            raw_key = api_key.encode("latin-1")
        except UnicodeEncodeError:
            return None
        if any(
            value < _ASCII_CONTROL_END or value == _ASCII_DELETE for value in raw_key
        ):
            return None
    headers = {"Accept": "application/json"}
    if supplier.protocol == "anthropic_messages":
        headers["anthropic-version"] = _ANTHROPIC_VERSION
        if api_key:
            headers["x-api-key"] = api_key
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


async def _list_pages(
    client: httpx.AsyncClient,
    supplier: SupplierConfig,
    headers: dict[str, str],
) -> SupplierModelListing:
    """Collect a bounded complete model list or return its first failure."""
    url = _models_url(supplier)
    models: dict[str, SupplierModel] = {}
    cursor: str | None = None
    seen_cursors: set[str] = set()
    failure: ModelListErrorCode | Literal["unsupported"] | None = None
    for page_index in range(_MAX_PAGES):
        params = _page_params(supplier, cursor)
        payload, error = await _fetch_page(
            client,
            url,
            headers=headers,
            params=params,
            unsupported_on_missing=page_index == 0,
        )
        if error is not None:
            failure = error
            break
        if payload is None:
            failure = "invalid_response"
            break
        items, has_more, last_id, error = _parse_page(payload)
        if error is not None:
            failure = error
            break
        error = _collect_models(items, models)
        if error is not None:
            failure = error
            break
        if not has_more:
            break
        cursor, error = _next_cursor(supplier, last_id, page_index, seen_cursors)
        if error is not None:
            failure = error
            break
        assert cursor is not None
        seen_cursors.add(cursor)

    if failure == "unsupported":
        return SupplierModelListing(status="unsupported")
    if failure is not None:
        return SupplierModelListing(status="failed", error_code=failure)
    values = tuple(models.values())
    return SupplierModelListing(
        status="available" if values else "empty",
        models=values,
    )


async def _fetch_page(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, str],
    unsupported_on_missing: bool,
) -> tuple[
    Mapping[str, object] | None,
    ModelListErrorCode | Literal["unsupported"] | None,
]:
    """Read one bounded JSON response and map transport failures safely."""
    error: ModelListErrorCode | Literal["unsupported"] | None = None
    body: bytes | None = None
    try:
        async with client.stream(
            "GET",
            url,
            headers=headers,
            params=params,
            follow_redirects=False,
        ) as response:
            error = _response_error(
                response.status_code,
                unsupported_on_missing=unsupported_on_missing,
            )
            if error is None:
                body, error = await _read_body(response)
    except httpx.TimeoutException:
        error = "timeout"
    except httpx.HTTPError:
        error = "network_error"
    if error is not None:
        return None, error
    if body is None:
        return None, "invalid_response"
    try:
        payload = json.loads(body)
    except json.JSONDecodeError, UnicodeDecodeError:
        return None, "invalid_response"
    if not isinstance(payload, Mapping) or not all(
        isinstance(key, str) for key in payload
    ):
        return None, "invalid_response"
    return payload, None


def _response_error(
    status_code: int,
    *,
    unsupported_on_missing: bool,
) -> ModelListErrorCode | Literal["unsupported"] | None:
    """Map HTTP status without retaining or returning its upstream body."""
    if _HTTP_OK <= status_code < _HTTP_MULTIPLE_CHOICES:
        return None
    if unsupported_on_missing and status_code in {404, 405, 501}:
        return "unsupported"
    if status_code in {401, 403}:
        return "unauthorized"
    if status_code == _HTTP_TOO_MANY_REQUESTS:
        return "rate_limited"
    if _HTTP_MULTIPLE_CHOICES <= status_code < _HTTP_REDIRECT_END:
        return "redirect_rejected"
    return "upstream_error"


async def _read_body(
    response: httpx.Response,
) -> tuple[bytes | None, ModelListErrorCode | None]:
    """Read at most one bounded response page after checking its declared size."""
    length = response.headers.get("content-length")
    if length is not None and length.isdecimal() and int(length) > _MAX_PAGE_BYTES:
        return None, "response_too_large"
    body = bytearray()
    async for chunk in response.aiter_bytes(65_536):
        body.extend(chunk)
        if len(body) > _MAX_PAGE_BYTES:
            return None, "response_too_large"
    return bytes(body), None


def _parse_page(
    payload: Mapping[str, object],
) -> tuple[list[object], bool, str | None, ModelListErrorCode | None]:
    """Validate the shared data array and optional cursor fields."""
    items = payload.get("data")
    has_more = payload.get("has_more", False)
    last_id = payload.get("last_id")
    if not isinstance(items, list) or not isinstance(has_more, bool):
        return [], False, None, "invalid_response"
    if last_id is not None and (not isinstance(last_id, str) or not last_id.strip()):
        return [], False, None, "invalid_response"
    if has_more and last_id is None:
        return [], False, None, "pagination_error"
    return items, has_more, last_id, None


def _collect_models(
    items: list[object], models: dict[str, SupplierModel]
) -> ModelListErrorCode | None:
    """Validate page identities and add each model ID once in source order."""
    if len(items) > _MAX_MODELS:
        return "too_many_models"
    valid_count = 0
    for item in items:
        model = _model(item)
        if model is not None:
            valid_count += 1
            models.setdefault(model.id, model)
    if items and not valid_count:
        return "invalid_response"
    if len(models) > _MAX_MODELS:
        return "too_many_models"
    return None


def _next_cursor(
    supplier: SupplierConfig,
    last_id: str | None,
    page_index: int,
    seen_cursors: set[str],
) -> tuple[str | None, ModelListErrorCode | None]:
    """Validate cursor progress before making another request."""
    if (
        supplier.protocol != "anthropic_messages"
        or last_id is None
        or last_id in seen_cursors
        or page_index + 1 == _MAX_PAGES
    ):
        return None, "pagination_error"
    return last_id, None


def _page_params(supplier: SupplierConfig, cursor: str | None) -> dict[str, str]:
    """Add pagination parameters only to the Anthropic Messages protocol."""
    if supplier.protocol != "anthropic_messages":
        return {}
    params = {"limit": str(_PAGE_SIZE)}
    if cursor is not None:
        params["after_id"] = cursor
    return params


def _model(value: object) -> SupplierModel | None:
    """Keep bounded model identity and display text from an unknown API payload."""
    if not isinstance(value, Mapping):
        return None
    model_id = value.get("id")
    if (
        not isinstance(model_id, str)
        or not model_id.strip()
        or len(model_id) > _MODEL_ID_LENGTH
    ):
        return None
    model_id = model_id.strip()
    name = value.get("display_name", value.get("name"))
    if not isinstance(name, str) or not name.strip() or len(name) > _MODEL_NAME_LENGTH:
        name = model_id
    return SupplierModel(id=model_id, name=name.strip())


def _models_url(supplier: SupplierConfig) -> str:
    """Append the protocol-specific list path without losing endpoint prefixes."""
    parts = urlsplit(supplier.base_url)
    path = parts.path.rstrip("/")
    if supplier.protocol == "anthropic_messages":
        path = path.removesuffix("/v1") + "/v1/models"
    else:
        path += "/models"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))
