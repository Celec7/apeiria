"""Verify management configuration, diagnostics, extensions, updates and restart."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from apeiria import config
from tests.support.update_execution import project as project


@asynccontextmanager
async def _webtools_client(root) -> AsyncIterator:
    """Mount only the webtools settings routes on an initialized instance."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from apeiria.credentials import Credentials
    from apeiria.web.routes.auth import administrator
    from apeiria.web.routes.webtools import router
    from apeiria.web.settings import WebSettingsSaves
    from tests.support.state import install_state

    snapshot = config.initialize(root / "data/config.yaml")
    credentials = Credentials(root / "data")
    reference = credentials.put("old-key")
    webtools = type(snapshot.config.apeiria.webtools).model_validate(
        {
            **snapshot.config.apeiria.webtools.model_dump(mode="json"),
            "providers": {"deepseek": {"enabled": True, "credential": reference}},
        }
    )
    apeiria = snapshot.config.apeiria.model_copy(update={"webtools": webtools})
    snapshot = config.save(
        snapshot.config.model_copy(update={"apeiria": apeiria}),
        root / "data/config.yaml",
        expected_revision=snapshot.revision,
    )
    app = FastAPI()
    saves = WebSettingsSaves(root / "data/config.yaml", root, credentials)
    saves.start()
    install_state(
        app,
        root=root,
        credentials=credentials,
        applied_config=snapshot.config,
        webtools_saves=saves,
        webtools=None,
    )
    app.include_router(router, prefix="/api")
    app.dependency_overrides[administrator] = lambda: "admin"
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client
    finally:
        await saves.close()


async def test_webtools_search_read_and_redaction(tmp_path) -> None:
    """Hide credential references and replace a secret without exposing it."""
    from apeiria.credentials import Credentials

    async with _webtools_client(tmp_path) as client:
        before = (await client.get("/api/webtools/settings")).json()
        assert before["credentials"]["deepseek"] is True
        assert "old-key" not in json.dumps(before)
        response = await client.put(
            "/api/webtools/settings",
            json={
                "expected_revision": before["revision"],
                "settings": {
                    "enabled": False,
                    "providers": {"deepseek": {"enabled": True}},
                },
                "credential_updates": {
                    "deepseek": {"action": "replace", "secret": "new-key"}
                },
            },
        )
    assert response.status_code == 200
    assert response.json()["credentials"]["deepseek"] is True
    assert response.json()["applied"] is False
    saved = config.load(tmp_path / "data/config.yaml")
    reference = saved.config.apeiria.webtools.providers["deepseek"].credential
    assert reference is not None
    assert Credentials(tmp_path / "data").get(reference) == "new-key"


def _webtools_service(tmp_path, *, handler):
    """Build a WebTools service whose only network is a fixture transport."""
    import httpx

    from apeiria.credentials import Credentials
    from apeiria.webtools import Settings
    from apeiria.webtools.service import WebTools

    credentials = Credentials(tmp_path / "credentials")
    reference = credentials.put("fixture-secret")
    settings = Settings(
        enabled=True,
        search_provider="tavily",
        reader_provider="jina",
        providers={
            "tavily": {"enabled": True, "credential": reference},
            "jina": {"enabled": True, "credential": None},
        },
    )
    service = WebTools(settings, credentials)
    service._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return service


async def test_webtools_search_normalizes_and_reader_rejects_local(tmp_path) -> None:
    """Interleave unique search results and reject local read targets before network."""
    import asyncio
    import time

    import httpx
    import pytest as pytest_module

    from apeiria.webtools import WebError

    calls = 0

    async def search(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "one", "url": "https://example.org/one", "content": "a"},
                    {"title": "two", "url": "https://example.org/two", "content": "b"},
                ]
            },
        )

    service = _webtools_service(tmp_path, handler=search)
    try:
        result = await service.search(
            ("first",),
            limit=2,
            deadline=time.monotonic() + 5,
            cancelled=asyncio.Event(),
        )
        assert [item.title for item in result.results] == ["one", "two"]
    finally:
        await service.close()

    async def read(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"data": {"content": "body"}})

    service = _webtools_service(tmp_path, handler=read)
    try:
        for url in (
            "http://localhost/private",
            "http://127.0.0.1/private",
            "https://[invalid/",
            "https://example.org:bad/page",
        ):
            with pytest_module.raises(WebError, match="invalid_url"):
                await service.read(
                    url,
                    deadline=time.monotonic() + 5,
                    cancelled=asyncio.Event(),
                )
    finally:
        await service.close()
    assert calls == 0
