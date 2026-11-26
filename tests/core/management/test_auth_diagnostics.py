"""Verify management configuration, diagnostics, extensions, updates and restart."""

from apeiria import config
from tests.support.update_execution import project as project
from tests.support.web import PASSWORD


async def test_api_auth_guard_matrix(client) -> None:
    """Require an administrator session for every management owner."""
    for path in (
        "/api/status",
        "/api/config",
        "/api/diagnostics",
        "/api/access",
        "/api/messages/history",
        "/api/messages/channels",
        "/api/models/settings",
        "/api/extensions/plugins",
        "/api/updates/status",
    ):
        response = await client.get(path)
        assert response.status_code == 401, path


async def test_diagnostics_are_authenticated_and_isolated(client) -> None:
    """Report owner failures independently without exposing secrets."""
    assert (await client.get("/api/diagnostics")).status_code == 401
    await client.post(
        "/api/auth/login", json={"username": "admin", "password": PASSWORD}
    )
    response = await client.get("/api/diagnostics")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    checks = {item["name"]: item for item in response.json()["checks"]}
    assert checks["configuration"]["status"] == "failed"
    assert checks["credentials"]["status"] == "passed"
    assert checks["database"]["status"] == "blocked"
    assert checks["extensions"]["status"] == "failed"
    assert PASSWORD not in response.text


async def test_superuser_web_management_persists_and_rejects_conflicts(
    client, app
) -> None:
    """Persist a grant, reject a stale revoke, then revoke with the current revision."""
    from apeiria.platforms import PlatformIdentity

    path = app.state.runtime.root / "data/config.yaml"
    initial = config.initialize(path)
    assert (await client.get("/api/superusers")).status_code == 401
    await client.post(
        "/api/auth/login", json={"username": "admin", "password": PASSWORD}
    )
    read = await client.get("/api/superusers")
    assert read.status_code == 200
    assert read.json()["identities"] == []
    identity = "webchat:alice"
    grant = await client.put(
        "/api/superusers",
        json={"identity": identity, "expected_revision": initial.revision},
    )
    assert grant.status_code == 200
    assert grant.json()["applied"] is True
    assert app.state.runtime.superusers.allows(PlatformIdentity("webchat", "alice"))
    assert config.load(path).config.nonebot["superusers"] == [identity]
    conflict = await client.request(
        "DELETE",
        "/api/superusers",
        json={"identity": identity, "expected_revision": initial.revision},
    )
    assert conflict.status_code == 409
    current = (await client.get("/api/superusers")).json()
    revoke = await client.request(
        "DELETE",
        "/api/superusers",
        json={"identity": identity, "expected_revision": current["revision"]},
    )
    assert revoke.status_code == 200
    assert revoke.json()["identities"] == []
