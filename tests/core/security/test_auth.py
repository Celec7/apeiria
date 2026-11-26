"""Verify authentication, access, claims and secret boundaries."""

from tests.support.web import PASSWORD

SUDO_SETUP = """
from nonebot import on_command

probe = on_command("sudo-probe", block=True)

@probe.handle()
async def probe_target():
    await probe.finish("probed")
"""


async def test_admin_session_and_origin_guard(client) -> None:
    """Reject anonymous and cross-origin requests and expire the session."""
    assert (await client.get("/api/status")).status_code == 401
    cross_origin = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": PASSWORD},
        headers={"Origin": "https://other.example"},
    )
    assert cross_origin.status_code == 403
    assert not client.cookies

    response = await client.post(
        "/api/auth/login", json={"username": "admin", "password": PASSWORD}
    )
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie and "Path=/api" in cookie
    assert response.headers["cache-control"] == "no-store"
    assert (await client.get("/api/auth/session")).json() == {"username": "admin"}
    assert (await client.post("/api/auth/logout")).status_code == 200
    assert (await client.get("/api/auth/session")).status_code == 401


async def test_password_change_revokes_all_sessions(app, client) -> None:
    """Reject the old password and revoke every live session after a change."""
    from httpx import ASGITransport, AsyncClient

    assert (
        await client.post(
            "/api/auth/login", json={"username": "admin", "password": PASSWORD}
        )
    ).status_code == 200
    async with AsyncClient(
        transport=ASGITransport(app), base_url="http://test"
    ) as other:
        assert (
            await other.post(
                "/api/auth/login", json={"username": "admin", "password": PASSWORD}
            )
        ).status_code == 200
        wrong = await client.post(
            "/api/auth/password",
            json={"old_password": "incorrect", "new_password": "new-password"},
        )
        assert wrong.status_code == 400
        assert "incorrect" not in wrong.text and "new-password" not in wrong.text
        assert (await other.get("/api/auth/session")).status_code == 200
        changed = await client.post(
            "/api/auth/password",
            json={"old_password": PASSWORD, "new_password": "new-password"},
        )
        assert changed.status_code == 200
        assert "Max-Age=0" in changed.headers["set-cookie"]
        assert (await client.get("/api/auth/session")).status_code == 401
        assert (await other.get("/api/auth/session")).status_code == 401
    assert (
        await client.post(
            "/api/auth/login", json={"username": "admin", "password": PASSWORD}
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/auth/login", json={"username": "admin", "password": "new-password"}
        )
    ).status_code == 200
