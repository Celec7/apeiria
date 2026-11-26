"""Call configured web providers through bounded, normalized HTTP operations."""

import asyncio
import ipaddress
import json
import time
from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit

import httpx

from apeiria.credentials import CredentialError, Credentials
from apeiria.webtools.config import ProviderName, Settings
from apeiria.webtools.types import Page, QueryResult, SearchHit, SearchResult, WebError

MAX_QUERIES = 8
MAX_QUERY_LENGTH = 128
MAX_RESULTS_PER_QUERY = 10
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_PAGE_CHARACTERS = 1_000_000
MAX_CONCURRENCY = 3
REQUEST_TIMEOUT = 30.0
MAX_TRANSIENT_RETRIES = 1
RETRY_DELAY = 0.2
MAX_URL_LENGTH = 8192
MAX_PORT = 65535
HTTP_OK = 200
HTTP_REQUEST_TIMEOUT = 408
HTTP_ACCOUNT_LIMIT = 402
HTTP_RATE_LIMIT = 429
HTTP_SERVER_ERROR = 500
PROVIDER_URLS = {
    "deepseek": "https://api.deepseek.com",
    "tavily": "https://api.tavily.com",
    "exa": "https://api.exa.ai",
    "jina": "https://r.jina.ai",
}


class WebTools:
    """Own selected provider calls without sharing Models generation semantics."""

    def __init__(self, settings: Settings, credentials: Credentials) -> None:
        """Bind immutable configuration and credentials without creating a client."""
        self.settings = settings
        self._credentials = credentials
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        """Create the bounded HTTP client when the owning app starts."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(REQUEST_TIMEOUT),
                limits=httpx.Limits(max_connections=MAX_CONCURRENCY),
                follow_redirects=False,
                headers={"Accept-Encoding": "identity", "User-Agent": "Apeiria-Web"},
            )

    async def close(self) -> None:
        """Close the provider client after active Harness work has stopped."""
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def search(
        self,
        queries: tuple[str, ...],
        *,
        limit: int,
        deadline: float,
        cancelled: asyncio.Event,
    ) -> SearchResult:
        """Search validated unique queries concurrently with per-query outcomes."""
        normalized = _validate_queries(queries, limit)
        provider = self.settings.search_provider
        if provider is None or provider == "jina":
            raise WebError("provider_unavailable")
        semaphore = asyncio.Semaphore(MAX_CONCURRENCY)

        async def execute(query: str) -> QueryResult:
            async with semaphore:
                _check(deadline, cancelled)
                try:
                    hits = await self._search_one(
                        provider, query, limit, deadline=deadline, cancelled=cancelled
                    )
                except WebError as exc:
                    return QueryResult(query=query, status="failed", error=exc.code)
                return QueryResult(query=query, status="success", results=hits)

        tasks = [asyncio.create_task(execute(query)) for query in normalized]
        try:
            outcomes = await _wait_all(tasks, deadline, cancelled)
        except BaseException:
            await _cancel(tasks)
            raise
        failed = tuple(item.query for item in outcomes if item.status == "failed")
        seen: set[str] = set()
        ordered: list[SearchHit] = []
        max_rank = max((len(item.results) for item in outcomes), default=0)
        for rank in range(max_rank):
            for outcome in outcomes:
                if rank >= len(outcome.results):
                    continue
                hit = outcome.results[rank]
                identity = _url_identity(hit.url)
                if identity not in seen:
                    seen.add(identity)
                    ordered.append(hit)
        return SearchResult(
            queries=tuple(outcomes),
            results=tuple(ordered),
            missing_queries=failed,
        )

    async def read(
        self,
        url: str,
        *,
        deadline: float,
        cancelled: asyncio.Event,
    ) -> Page:
        """Fetch one public HTTP(S) URL using the selected reader exactly once."""
        normalized_url = _validate_url(url)
        provider = self.settings.reader_provider
        if provider is None:
            raise WebError("provider_unavailable")
        data = await self._provider_read(
            provider, normalized_url, deadline=deadline, cancelled=cancelled
        )
        title = _string(data.get("title"))
        content = _string(data.get("content"))
        final_url = _optional_string(data.get("url"))
        if not content:
            raise WebError("empty_page")
        if len(content) > MAX_PAGE_CHARACTERS:
            content = content[:MAX_PAGE_CHARACTERS]
            locally_truncated = True
        else:
            locally_truncated = False
        return Page(
            url=normalized_url,
            final_url=final_url,
            title=title,
            content=content,
            locally_truncated=locally_truncated,
        )

    async def _search_one(
        self,
        provider: ProviderName,
        query: str,
        limit: int,
        *,
        deadline: float,
        cancelled: asyncio.Event,
    ) -> tuple[SearchHit, ...]:
        """Map one provider search response into stable result values."""
        key = await self._key(provider)
        if provider == "deepseek":
            path = "/v1/tools/search"
            headers = _bearer(key)
            body = {"query": query, "count": limit, "need_content": False}
        elif provider == "tavily":
            path = "/search"
            headers = _bearer(key)
            body = {"query": query, "max_results": limit, "include_answer": False}
        else:
            path = "/search"
            headers = {"x-api-key": key}
            body = {
                "query": query,
                "numResults": limit,
                "contents": {"text": {"maxCharacters": 1200}},
            }
        response = await self._request(
            "POST",
            PROVIDER_URLS[provider] + path,
            headers=headers,
            json_body=body,
            deadline=deadline,
            cancelled=cancelled,
        )
        values = response.get("results")
        if not isinstance(values, list):
            raise WebError("invalid_response")
        results: list[SearchHit] = []
        for index, value in enumerate(values[:limit], start=1):
            if not isinstance(value, Mapping):
                continue
            target = _string(value.get("url"))
            if not target:
                continue
            try:
                target = _validate_url(target)
            except WebError:
                continue
            excerpt = (
                _string(value.get("summary"))
                or _string(value.get("content"))
                or _string(value.get("snippet"))
            )
            results.append(
                SearchHit(
                    query=query,
                    rank=index,
                    title=_string(value.get("title")),
                    url=target,
                    excerpt=excerpt[:2000],
                    published_at=_optional_string(
                        value.get(
                            "published_date",
                            value.get("publishedDate", value.get("date")),
                        )
                    ),
                )
            )
        return tuple(results)

    async def _provider_read(
        self,
        provider: ProviderName,
        url: str,
        *,
        deadline: float,
        cancelled: asyncio.Event,
    ) -> dict[str, object]:
        """Call one reader protocol and preserve only known page metadata."""
        key = await self._key(provider, optional=provider == "jina")
        if provider == "deepseek":
            endpoint = PROVIDER_URLS[provider] + "/v1/tools/fetch"
            headers = _bearer(key)
            body = {"url": url}
            return await self._request(
                "POST",
                endpoint,
                headers=headers,
                json_body=body,
                deadline=deadline,
                cancelled=cancelled,
            )
        if provider == "tavily":
            endpoint = PROVIDER_URLS[provider] + "/extract"
            headers = _bearer(key)
            body = {"urls": [url], "format": "markdown"}
            response = await self._request(
                "POST",
                endpoint,
                headers=headers,
                json_body=body,
                deadline=deadline,
                cancelled=cancelled,
            )
            failed = response.get("failed_results")
            results = response.get("results")
            if isinstance(failed, list) and failed:
                raise WebError("page_unavailable")
            if (
                not isinstance(results, list)
                or not results
                or not isinstance(results[0], Mapping)
            ):
                raise WebError("invalid_response")
            item = results[0]
            return {
                "title": _string(item.get("title")),
                "url": _string(item.get("url")),
                "content": _string(item.get("raw_content", item.get("content"))),
            }
        if provider == "exa":
            endpoint = PROVIDER_URLS[provider] + "/contents"
            headers = {"x-api-key": key}
            body = {"urls": [url], "text": True}
            response = await self._request(
                "POST",
                endpoint,
                headers=headers,
                json_body=body,
                deadline=deadline,
                cancelled=cancelled,
            )
            results = response.get("results")
            if (
                not isinstance(results, list)
                or not results
                or not isinstance(results[0], Mapping)
            ):
                raise WebError("page_unavailable")
            item = results[0]
            return {
                "title": _string(item.get("title")),
                "url": _string(item.get("url")),
                "content": _string(item.get("text")),
            }
        endpoint = PROVIDER_URLS[provider] + "/"
        headers = {"Accept": "application/json"}
        if key:
            headers.update(_bearer(key))
        response = await self._request(
            "POST",
            endpoint,
            headers=headers,
            json_body={"url": url},
            deadline=deadline,
            cancelled=cancelled,
        )
        data = response.get("data")
        if not isinstance(data, Mapping):
            raise WebError("invalid_response")
        return {
            "title": _string(data.get("title")),
            "url": _string(data.get("url")),
            "content": _string(data.get("content")),
        }

    async def _key(self, provider: ProviderName, *, optional: bool = False) -> str:
        """Resolve one selected credential off the event loop without exposing it."""
        config = self.settings.providers.get(provider)
        if config is None or not config.enabled:
            raise WebError("provider_unavailable")
        if config.credential is None:
            if optional:
                return ""
            raise WebError("credential_unavailable")
        try:
            return await asyncio.to_thread(self._credentials.get, config.credential)
        except CredentialError as exc:
            raise WebError("credential_unavailable") from exc

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: Mapping[str, object],
        deadline: float,
        cancelled: asyncio.Event,
    ) -> dict[str, object]:
        """Read a bounded JSON response with one same-provider transient retry."""
        client = self._client
        if client is None:
            raise WebError("service_unavailable")
        for attempt in range(MAX_TRANSIENT_RETRIES + 1):
            _check(deadline, cancelled)
            request = asyncio.create_task(
                _read_response(client, method, url, headers, json_body)
            )
            cancellation = asyncio.create_task(cancelled.wait())
            try:
                remaining = min(REQUEST_TIMEOUT, deadline - time.monotonic())
                done, _ = await asyncio.wait(
                    {request, cancellation},
                    timeout=max(0.0, remaining),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if cancellation in done and cancelled.is_set():
                    request.cancel()
                    await _cancel((request,))
                    raise asyncio.CancelledError  # noqa: TRY301 - cancellation boundary.
                if request not in done:
                    request.cancel()
                    await _cancel((request,))
                    raise WebError("timeout")  # noqa: TRY301 - request deadline boundary.
                status, payload = request.result()
            except WebError as exc:
                if attempt < MAX_TRANSIENT_RETRIES and exc.code == "network_error":
                    delay = min(RETRY_DELAY, max(0, deadline - time.monotonic()))
                    await _delay_or_cancel(cancelled, delay)
                    continue
                raise
            except asyncio.CancelledError:
                request.cancel()
                await _cancel((request,))
                raise
            finally:
                cancellation.cancel()
                await _cancel((cancellation,))
            if status == HTTP_OK:
                return payload
            code = _status_code(status)
            if attempt < MAX_TRANSIENT_RETRIES and (
                status in {HTTP_REQUEST_TIMEOUT, HTTP_RATE_LIMIT}
                or status >= HTTP_SERVER_ERROR
            ):
                delay = min(RETRY_DELAY, max(0, deadline - time.monotonic()))
                await _delay_or_cancel(cancelled, delay)
                continue
            raise WebError(code)
        raise WebError("upstream_error")


async def _read_response(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    body: Mapping[str, object],
) -> tuple[int, dict[str, object]]:
    """Stream and parse a finite JSON provider response."""
    try:
        async with client.stream(method, url, headers=headers, json=body) as response:
            if response.status_code != HTTP_OK:
                return response.status_code, {}
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise WebError("response_too_large")
                chunks.append(chunk)
    except httpx.TimeoutException as exc:
        raise WebError("timeout") from exc
    except httpx.HTTPError as exc:
        raise WebError("network_error") from exc
    try:
        value = json.loads(b"".join(chunks))
    except (ValueError, UnicodeError) as exc:
        raise WebError("invalid_response") from exc
    if not isinstance(value, dict):
        raise WebError("invalid_response")
    return 200, value


def _validate_queries(queries: tuple[str, ...], limit: int) -> tuple[str, ...]:
    """Validate every input before dispatch and preserve first exact occurrence."""
    if not 1 <= len(queries) <= MAX_QUERIES or not 1 <= limit <= MAX_RESULTS_PER_QUERY:
        raise WebError("invalid_arguments")
    if any(not query.strip() or len(query) > MAX_QUERY_LENGTH for query in queries):
        raise WebError("invalid_arguments")
    return tuple(dict.fromkeys(queries))


def _validate_url(value: str) -> str:
    """Reject malformed, credential-bearing and local-network target URLs."""
    if not value or len(value) > MAX_URL_LENGTH:
        raise WebError("invalid_url")
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        port = parts.port
        httpx.URL(value)
    except (ValueError, httpx.InvalidURL) as exc:
        raise WebError("invalid_url") from exc
    try:
        address = ipaddress.ip_address(hostname or "")
    except ValueError:
        address = None
    if (
        parts.scheme not in {"https", "http"}
        or not hostname
        or parts.username is not None
        or parts.password is not None
        or (port is not None and not 1 <= port <= MAX_PORT)
        or (address is not None and not address.is_global)
        or hostname.lower() in {"localhost", "localhost.localdomain"}
        or hostname.lower().endswith((".localhost", ".local"))
    ):
        raise WebError("invalid_url")
    return value


def _url_identity(value: str) -> str:
    """Drop fragments for exact-page de-duplication while preserving source URL."""
    parts = urlsplit(value)
    return parts._replace(fragment="").geturl().rstrip("/")


def _bearer(key: str) -> dict[str, str]:
    """Build one provider authentication header without logging its value."""
    return {"Authorization": f"Bearer {key}"}


def _status_code(status: int) -> str:
    """Map upstream statuses to stable safe error categories."""
    if status in {401, 403}:
        return "authentication_or_policy_error"
    if status == HTTP_ACCOUNT_LIMIT:
        return "account_or_credit_error"
    if status == HTTP_RATE_LIMIT:
        return "rate_limited"
    if status == HTTP_REQUEST_TIMEOUT or status >= HTTP_SERVER_ERROR:
        return "upstream_error"
    return "request_rejected"


def _check(deadline: float, cancelled: asyncio.Event) -> None:
    """Reject new provider work after cancellation or the shared deadline."""
    if cancelled.is_set():
        raise asyncio.CancelledError
    if time.monotonic() >= deadline:
        raise WebError("timeout")


async def _wait_all(
    tasks: list[asyncio.Task[QueryResult]], deadline: float, cancelled: asyncio.Event
) -> list[QueryResult]:
    """Wait for all queries under one deadline and one cooperative cancel signal."""
    gather = asyncio.create_task(_collect_queries(tasks))
    cancellation = asyncio.create_task(cancelled.wait())
    try:
        remaining = deadline - time.monotonic()
        done, _ = await asyncio.wait(
            {gather, cancellation},
            timeout=max(0.0, remaining),
            return_when=asyncio.FIRST_COMPLETED,
        )
        if cancellation in done and cancelled.is_set():
            raise asyncio.CancelledError  # noqa: TRY301 - cancellation boundary.
        if gather not in done:
            gather.cancel()
            await _cancel((gather,))
            raise WebError("timeout")
        return gather.result()
    except asyncio.CancelledError:
        await _cancel((gather,))
        await _cancel(tasks)
        raise
    finally:
        cancellation.cancel()
        await _cancel((cancellation,))


async def _delay_or_cancel(cancelled: asyncio.Event, delay: float) -> None:
    """Make the single retry wait interruptible by the owning Run."""
    if delay <= 0:
        return
    try:
        await asyncio.wait_for(cancelled.wait(), timeout=delay)
    except TimeoutError:
        return
    raise asyncio.CancelledError


async def _collect_queries(
    tasks: list[asyncio.Task[QueryResult]],
) -> list[QueryResult]:
    """Await every query and preserve their original request order."""
    return list(await asyncio.gather(*tasks))


async def _cancel[T](
    tasks: Sequence[asyncio.Task[T]],
) -> None:
    """Cancel and await owned tasks without leaking cancellation warnings."""
    for task in tasks:
        if not task.done():
            task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def _string(value: object) -> str:
    """Keep only an actual string field from an untrusted provider response."""
    return value if isinstance(value, str) else ""


def _optional_string(value: object) -> str | None:
    """Normalize optional provider metadata without inventing values."""
    result = _string(value)
    return result or None
