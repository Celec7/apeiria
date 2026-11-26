"""Verify sudo at the native application entry point."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from apeiria import config, db
from apeiria.admin import set_password
from tests.support.webchat import dispatch_status

SETUP = """
from arclet.alconna import Alconna
from nonebot import on_command
from nonebot.adapters import Event
from nonebot.permission import SUPERUSER
from nonebot_plugin_alconna import on_alconna
from nonebot_plugin_alconna.uniseg import MsgTarget, UniMessage
from nonebot_plugin_uninfo import Uninfo

probe = on_alconna(Alconna("sudo-probe"), use_cmd_start=True, block=True)

@probe.handle()
async def show_context(session: Uninfo, target: MsgTarget):
    await UniMessage.text("to target").send(target=target)
    await probe.finish(f"{session.user.id} in {session.scene.id}")

protected = on_command("sudo-protected", permission=SUPERUSER, block=True)

@protected.handle()
async def show_privilege():
    await protected.finish("privileged")

literal = on_command("sudo-literal", block=True)

@literal.handle()
async def show_literal(event: Event):
    await literal.finish(event.get_plaintext())
"""


def _send(client: httpx.Client, conversation: str, text: str) -> None:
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
        if dispatch_status(client, message) == "processed":
            return
        time.sleep(0.01)
    pytest.fail("Native input was not processed")


def _outbound(client: httpx.Client, channel: int) -> list[str]:
    response = client.get("/api/messages/history", params={"channel_id": channel})
    response.raise_for_status()
    return [item["text"] for item in response.json() if item["direction"] == "out"]


@pytest.fixture
def sudo_instance(tmp_path: Path) -> Path:
    """Make an initialized instance with one native superuser and Harness off."""
    path = tmp_path / "data/config.yaml"
    snapshot = config.initialize(path)
    snapshot.config.nonebot["superusers"] = ["webchat:owner"]
    config.save(snapshot.config, path, expected_revision=snapshot.revision)
    db.initialize(tmp_path / "data/apeiria.db")
    set_password(tmp_path / "data/admin.json", "admin", "sudo-password", create=True)
    return tmp_path


def test_native_sudo_without_harness(sudo_instance, native_server) -> None:
    """Check real caller permission, default Bot and separate reply destination."""
    tmp_path = sudo_instance
    with (
        native_server(tmp_path, setup=SETUP) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "sudo-password"}
        ).raise_for_status()
        channels = {}
        for identity, kind in [("owner", "private"), ("group", "group")]:
            response = client.post(
                "/api/webchat/conversations",
                json={"id": identity, "name": identity, "kind": kind},
            )
            response.raise_for_status()
            channels[identity] = response.json()["channel_id"]
        _send(client, "group", "/sudo -- /sudo-probe")
        assert _outbound(client, channels["group"]) == []
        _send(client, "owner", "/sudo -c group -- /sudo-probe")
        _send(client, "owner", "/sudo -u owner -- /sudo-protected")
        literal = '/sudo-literal  --next "a b" -- intact'
        _send(client, "owner", f"/sudo -- {literal}")
        assert _outbound(client, channels["owner"]) == [
            "webchat in group",
            "privileged",
            literal,
        ]
        assert _outbound(client, channels["group"]) == ["to target"]
        with closing(sqlite3.connect(tmp_path / "data/apeiria.db")) as connection:
            operations = connection.execute(
                "SELECT status, json_extract(request, '$.actor') "
                "FROM sudo_operations ORDER BY rowid"
            ).fetchall()
        assert operations == [
            ("returned", "webchat:webchat"),
            ("returned", "webchat:owner"),
            ("returned", "webchat:webchat"),
        ]
        owner_channel = channels["owner"]

    # Leave a durable claim behind as if the process ended during native dispatch.
    db_path = tmp_path / "data/apeiria.db"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute(
            "UPDATE sudo_operations SET status = 'dispatching', observation = NULL "
            "WHERE rowid = (SELECT MAX(rowid) FROM sudo_operations)"
        )
    with (
        native_server(tmp_path, setup=SETUP) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "sudo-password"}
        ).raise_for_status()
        _send(client, "owner", f"/sudo -- {literal}")
        assert _outbound(client, owner_channel) == [
            "webchat in group",
            "privileged",
            literal,
            "相同 sudo 操作的效果未确认",
        ]
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute(
            "SELECT status FROM sudo_operations ORDER BY rowid"
        ).fetchall() == [("returned",), ("returned",), ("unknown",)]


FAILURE_SETUP = (
    SETUP
    + """
import asyncio
from apeiria.plugins.sudo import commands, operations

commands.LOOKUP_TIMEOUT = 0.5
operations.DISPATCH_TIMEOUT = 0.5
prepare = commands.prepare

async def lookup(source, message, **kwargs):
    if message.extract_plain_text() == '/blocked-lookup':
        await asyncio.Event().wait()
    return await prepare(source, message, **kwargs)

commands.prepare = lookup

stalled = on_command('sudo-stalled', block=True)
@stalled.handle()
async def block_dispatch():
    await asyncio.Event().wait()
"""
)


def test_native_sudo_timeout_and_write_failure(sudo_instance, native_server) -> None:
    """Settle known unsent and potentially applied work conservatively."""
    db_path = sudo_instance / "data/apeiria.db"
    with (
        native_server(sudo_instance, setup=FAILURE_SETUP) as address,
        httpx.Client(base_url=address, timeout=5) as client,
        closing(sqlite3.connect(db_path)) as connection,
    ):
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "sudo-password"}
        ).raise_for_status()
        created = client.post(
            "/api/webchat/conversations", json={"id": "owner", "name": "Owner"}
        )
        created.raise_for_status()
        channel = created.json()["channel_id"]

        for command, reply in (
            ("/sudo", "用法：sudo [-u 用户] [-c 会话] -- 消息"),
            (
                "/sudo -x invalid -- /sudo-literal",
                "用法：sudo [-u 用户] [-c 会话] -- 消息",
            ),
            ("/sudo -u -- /sudo-literal", "用法：sudo [-u 用户] [-c 会话] -- 消息"),
            ("/sudo --", "请在 -- 后输入消息"),
            ("/sudo -c missing -- /sudo-literal", "目标会话不存在或不唯一"),
            ("/sudo -u outsider -- /sudo-literal", "执行用户与私聊不匹配"),
        ):
            previous = _outbound(client, channel)
            _send(client, "owner", command)
            assert _outbound(client, channel) == [*previous, reply]

        _send(client, "owner", "/sudo -- /blocked-lookup")
        assert _outbound(client, channel)[-1] == "核实 sudo 请求超时，未执行"

        connection.execute(
            "CREATE TRIGGER fixture_claim BEFORE INSERT ON sudo_operations "
            "BEGIN SELECT RAISE(ABORT, 'fixture claim failure'); END"
        )
        literal = "/sudo-literal write-test"
        _send(client, "owner", f"/sudo -- {literal}")
        assert _outbound(client, channel)[-1] == "sudo 操作记录不可用，未执行"
        assert connection.execute(
            "SELECT count(*) FROM sudo_operations"
        ).fetchone() == (0,)
        connection.execute("DROP TRIGGER fixture_claim")

        _send(client, "owner", "/sudo -- /sudo-stalled")
        assert _outbound(client, channel)[-1] == "sudo 结果未确认"
        assert connection.execute("SELECT status FROM sudo_operations").fetchall() == [
            ("unknown",)
        ]

        connection.execute(
            "CREATE TRIGGER fixture_settlement BEFORE UPDATE ON sudo_operations "
            "BEGIN SELECT RAISE(ABORT, 'fixture settlement failure'); END"
        )
        _send(client, "owner", f"/sudo -- {literal}")
        assert _outbound(client, channel)[-2:] == [literal, "sudo 结果未确认"]
        _send(client, "owner", f"/sudo -- {literal}")
        assert _outbound(client, channel)[-3:] == [
            literal,
            "sudo 结果未确认",
            "相同 sudo 操作的效果未确认",
        ]
        assert connection.execute(
            "SELECT status FROM sudo_operations ORDER BY rowid"
        ).fetchall() == [("unknown",), ("dispatching",)]
