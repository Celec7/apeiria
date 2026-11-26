"""Open bounded HTTP attachment streams with checked, pinned destination addresses."""

import asyncio
import socket
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus

import httpx

from apeiria.messaging.types import MAX_ATTACHMENT_SIZE, AttachmentError

MAX_REDIRECTS = 3
MAX_URL_LENGTH = 8192
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


@asynccontextmanager
async def stream(url: str) -> AsyncGenerator[AsyncIterator[bytes]]:
    """Follow bounded redirects and yield raw bytes from a pinned HTTP connection.

    Each hop resolves its destination before connecting to that exact address.
    Host and TLS SNI retain the original hostname. Each download owns its client
    and disables proxies and connection reuse across hostnames.
    """
    current = _url(url)
    async with httpx.AsyncClient(
        trust_env=False,
        http2=False,
        timeout=10,
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
    ) as client:
        for hop in range(MAX_REDIRECTS + 1):
            address = await _address(current)
            request = client.build_request(
                "GET", current, headers={"Accept-Encoding": "identity"}
            )
            request.url = current.copy_with(host=address)
            request.extensions["sni_hostname"] = current.raw_host.decode("ascii")
            response = await client.send(request, stream=True, follow_redirects=False)
            try:
                if response.status_code in REDIRECT_STATUSES:
                    if hop == MAX_REDIRECTS or not response.headers.get("location"):
                        reason = "附件下载重定向次数过多或目标缺失"
                        raise AttachmentError(reason)
                    current = _url(str(current.join(response.headers["location"])))
                    continue
                if response.status_code != HTTPStatus.OK:
                    reason = f"附件来源返回 HTTP {response.status_code}，引用可能已失效"
                    raise AttachmentError(reason)
                length = response.headers.get("content-length", "")
                if length.isdecimal() and int(length) > MAX_ATTACHMENT_SIZE:
                    reason = "附件不能超过 32 MiB"
                    raise AttachmentError(reason)
                if (
                    response.headers.get("content-encoding", "identity").lower()
                    != "identity"
                ):
                    reason = "附件来源返回了不支持的压缩传输"
                    raise AttachmentError(reason)
                yield response.aiter_raw(chunk_size=65536)
                return
            finally:
                await response.aclose()


def _url(value: str) -> httpx.URL:
    """Reject local paths, credentials, malformed URLs and unsupported schemes."""
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL as exc:
        reason = "附件来源 URL 无效"
        raise AttachmentError(reason) from exc
    if (
        len(value) > MAX_URL_LENGTH
        or url.scheme not in {"http", "https"}
        or not url.host
        or url.userinfo
    ):
        reason = "附件只接受无内嵌凭据的 HTTP 或 HTTPS 来源"
        raise AttachmentError(reason)
    return url.copy_with(fragment=None)


async def _address(url: httpx.URL) -> str:
    """Resolve one attachment host to a pinned address."""
    loop = asyncio.get_running_loop()
    addresses = await loop.getaddrinfo(
        url.host,
        url.port or (443 if url.scheme == "https" else 80),
        type=socket.SOCK_STREAM,
    )
    if not addresses:
        reason = "附件来源主机无法解析"
        raise AttachmentError(reason)
    values = sorted(addresses, key=lambda item: item[0] != socket.AF_INET)
    return str(values[0][4][0])
