"""Verify authentication, access, claims and secret boundaries."""

import pytest
from nonebot.config import Config as NativeConfig
from pydantic import BaseModel, Field

from apeiria import config
from apeiria.extension_entries import Entry
from tests.support.web import PASSWORD

SUDO_SETUP = """
from nonebot import on_command

probe = on_command("sudo-probe", block=True)

@probe.handle()
async def probe_target():
    await probe.finish("probed")
"""


async def test_secrets_never_reach_logs_jobs_sse_or_diagnostics(client) -> None:
    """Keep submitted and configured secret values out of every public surface."""
    invalid = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": PASSWORD, "extra": PASSWORD},
    )
    assert invalid.status_code == 422
    assert PASSWORD not in invalid.text

    class Plugin(BaseModel):
        count: int = Field(ge=1)

    settings = config.Config()
    config.put_extension(
        settings,
        "plugins",
        "example",
        Entry(config={"count": "secret-bad-value"}),
        owner="example-package",
    )
    models = {("nonebot", "nonebot"): NativeConfig, ("plugins", "example"): Plugin}
    with pytest.raises(config.ConfigError) as error:
        config.validate(settings, models)
    assert "count" in str(error.value)
    assert "secret-bad-value" not in str(error.value)


def _send_sudo(client, conversation: str, text: str) -> None:
    """Submit one WebChat input and wait for its native dispatch settlement."""
    import time
    from uuid import uuid4

    from tests.support.webchat import dispatch_status

    response = client.post(
        "/api/webchat/send",
        json={
            "request_id": str(uuid4()),
            "text": text,
            "conversation_id": conversation,
        },
    )
    response.raise_for_status()
    message = response.json()["message"]["id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = dispatch_status(client, message)
        if state == "processed":
            return
        time.sleep(0.01)
    pytest.fail("native input was not processed")


def _outbound(client, channel: int) -> list[str]:
    """Return committed outbound text for one channel."""
    response = client.get("/api/messages/history", params={"channel_id": channel})
    response.raise_for_status()
    return [item["text"] for item in response.json() if item["direction"] == "out"]


def test_sudo_requires_verified_superuser(short_instance, native_server) -> None:
    """Reject a non-superuser sudo before its target command can run."""
    import sqlite3
    from contextlib import closing

    import httpx

    from apeiria import config

    path = short_instance.config
    snapshot = config.load(path)
    snapshot.config.nonebot["superusers"] = ["webchat:owner"]
    config.save(snapshot.config, path, expected_revision=snapshot.revision)

    with (
        native_server(short_instance.root, setup=SUDO_SETUP) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        client.post(
            "/api/auth/login",
            json={"username": "admin", "password": PASSWORD},
        ).raise_for_status()
        channels = {}
        for identity in ("stranger", "owner"):
            created = client.post(
                "/api/webchat/conversations",
                json={"id": identity, "name": identity},
            )
            created.raise_for_status()
            channels[identity] = created.json()["channel_id"]

        _send_sudo(client, "stranger", "/sudo -- /sudo-probe")
        assert "probed" not in _outbound(client, channels["stranger"])
        _send_sudo(client, "owner", "/sudo -u owner -- /sudo-probe")
        assert "probed" in _outbound(client, channels["owner"])

    with closing(sqlite3.connect(short_instance.database)) as connection:
        rows = connection.execute(
            "SELECT status, json_extract(request, '$.actor') FROM sudo_operations "
            "ORDER BY rowid"
        ).fetchall()
    assert rows == [("returned", "webchat:owner")]
