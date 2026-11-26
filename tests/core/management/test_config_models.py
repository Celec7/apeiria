"""Verify management configuration, diagnostics, extensions, updates and restart."""

from contextlib import asynccontextmanager

from apeiria import config
from tests.support.update_execution import project as project
from tests.support.web import PASSWORD


async def test_config_and_model_settings_revision(client, tmp_path) -> None:
    """Preserve source conflicts, reject secrets and report restart semantics."""
    path = tmp_path / "data/config.yaml"
    config.initialize(path)
    assert (await client.get("/api/config")).status_code == 401
    await client.post(
        "/api/auth/login", json={"username": "admin", "password": PASSWORD}
    )
    first = (await client.get("/api/config")).json()
    values = first["values"]
    values["plugins"]["future-package"] = {
        "entries": {
            "future_plugin": {
                "load": "enabled",
                "config": {"nested": {"keys": [1, "keep"]}},
            }
        }
    }
    checked = await client.post("/api/config/check", json={"values": values})
    assert checked.status_code == 200
    result = await client.put(
        "/api/config",
        json={"values": values, "expected_revision": first["revision"]},
    )
    assert result.status_code == 200
    saved = result.json()
    assert saved["application"] == "restart_required"
    committed = config.load(path)
    future = config.extension_records(committed.config, "plugins")["future_plugin"][1]
    assert future.config["nested"]["keys"] == [1, "keep"]
    stale = await client.put(
        "/api/config",
        json={"source": first["source"], "expected_revision": first["revision"]},
    )
    assert stale.status_code == 409
    invalid = await client.post(
        "/api/config/check",
        json={"values": {"nonebot": {"port": "secret-bad-port"}}},
    )
    assert invalid.status_code == 422 and "secret-bad-port" not in invalid.text
    assert config.load(path) == committed


class _ModelAdmin:
    """Apply settings and expose only the model-admin reads the route requires."""

    def __init__(self) -> None:
        from apeiria.models import ModelSettings

        self.settings = ModelSettings(enabled=False)

    async def apply_settings(self, settings) -> None:
        self.settings = settings.model_copy(
            deep=True, update={"enabled": self.settings.enabled}
        )

    def settings_snapshot(self):
        return self.settings.model_copy(deep=True)

    def compat(self, _reference):
        from apeiria.models import WireCompat

        return WireCompat()

    async def calls(self, _filters):
        from apeiria.models.ledger import CallPage

        return CallPage(items=(), next_started_at_ms=None, next_id=None)

    async def call(self, _identity):
        return None

    async def daily(self, filters):
        from apeiria.models.ledger import DailyPage

        return DailyPage(items=(), total=0, offset=filters.offset, limit=filters.limit)


@asynccontextmanager
async def _model_settings_client(root, models):
    """Mount model settings routes with initialized configuration and secrets."""
    import httpx
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from apeiria.credentials import Credentials
    from apeiria.extension_entries import Entry
    from apeiria.models.catalog.service import ModelCatalog
    from apeiria.settings_save import ModelSettingsSaves
    from apeiria.web.routes.auth import administrator
    from apeiria.web.routes.models import router
    from tests.support.state import install_state

    path = root / "data/config.yaml"
    snapshot = config.initialize(path)
    config.put_extension(
        snapshot.config,
        "plugins",
        "example.disabled",
        Entry(load="disabled"),
        owner="example-package",
    )
    snapshot = config.save(snapshot.config, path, expected_revision=snapshot.revision)
    app = FastAPI()
    credentials = Credentials(root / "data/credentials")
    catalog = ModelCatalog(
        root,
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(
                    200, json={"data": [{"id": "upstream", "name": "Upstream"}]}
                )
            )
        ),
    )
    saves = ModelSettingsSaves(path, credentials, models)
    saves.start()
    install_state(
        app,
        root=root,
        models=models,
        credentials=credentials,
        model_catalog=catalog,
        applied_config=snapshot.config,
        settings_saves=saves,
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
        await catalog.close()


async def test_model_settings_web_save_applies_and_preserves_other_fields(
    tmp_path,
) -> None:
    """Apply one model settings save without losing sibling extension data."""
    models = _ModelAdmin()
    async with _model_settings_client(tmp_path, models) as client:
        before = (await client.get("/api/models/settings")).json()
        response = await client.put(
            "/api/models/settings",
            json={
                "expected_revision": before["revision"],
                "settings": {"enabled": False, "retries": 1},
            },
        )
        after = (await client.get("/api/models/settings")).json()
    assert response.status_code == 200
    assert response.json()["applied"] is True
    assert after["applied"] is True
    assert after["settings"]["retries"] == 1
    saved = config.load(tmp_path / "data/config.yaml").config
    assert saved.apeiria.models.retries == 1
    assert (
        config.extension_records(saved, "plugins")["example.disabled"][1].load
        == "disabled"
    )
