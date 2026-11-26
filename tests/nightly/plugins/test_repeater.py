"""Verify native group repeating, media identity and bounded round decisions."""

import json
import subprocess
import sys
import time
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import connect

from apeiria import config, db
from apeiria.admin import set_password
from tests.support.config_fixtures import set_extension_config
from tests.support.messaging import wait_for_outgoing_event
from tests.support.webchat import dispatch_status


def test_round_decisions_with_controlled_clock_and_probability() -> None:
    script = """
from unittest.mock import patch
import nonebot
nonebot.init()
assert nonebot.load_plugin("apeiria.plugins.repeater")
from apeiria.plugins.repeater import config, handlers, rounds as policy
from apeiria.plugins import address
Options, Rounds = config.Options, policy.Rounds
defaults = Options()
assert defaults.threshold == 3 and defaults.probability == .25
assert not defaults.allowlist and not defaults.blocklist
assert Options(threshold=2, probability=.3).threshold == 2
key = ("OneBot V11", "100", "onebot:300")
options = Options(probability=1, threshold=3, cooldown=10)
with (
    patch.object(policy.time, "monotonic", return_value=0) as clock,
    patch.object(policy.random, "random", return_value=0),
):
    rounds = Rounds()
    assert not rounds.advance(key, b"a", "1", options)
    assert not rounds.advance(key, b"a", "1", options)
    assert not rounds.advance(key, b"a", "2", options)
    assert rounds.advance(key, b"a", "1", options)
    assert not rounds.advance(key, b"a", "2", options)
    assert not rounds.advance(key, b"b", "1", options)
    assert not rounds.advance(key, b"b", "2", options)
    assert not rounds.advance(key, b"b", "1", options)
    clock.return_value = 10
    assert rounds.advance(key, b"b", "2", options)
    # Unsupported content breaks the run; Bot and group identity stay separate.
    assert not rounds.advance(key, None, "1", options)
    assert not rounds.advance(key, b"b", "2", options)
    assert not rounds.advance(("OneBot V11", "101", "onebot:300"), b"b", "1", options)
    assert not rounds.advance(("OneBot V11", "100", "onebot:301"), b"b", "2", options)
    clock.return_value = 311
    assert not rounds.advance(key, b"b", "1", options)
    rounds = Rounds()
    options = Options(probability=.5, threshold=2, cooldown=0)
    rounds.advance(key, b"a", "1", options)
    with patch.object(policy.random, "random", return_value=.9):
        assert not rounds.advance(key, b"a", "2", options)
    assert not rounds.advance(key, b"a", "2", options)
    assert rounds.advance(key, b"a", "1", options)
    assert not rounds.advance(key, b"a", "2", options)
    options = Options(probability=0)
    rounds = Rounds()
    assert not rounds.advance(key, b"a", "1", options)
    assert not rounds.advance(key, b"a", "2", options)
from apeiria.webchat import Message, MessageSegment as Segment
from nonebot_plugin_alconna.uniseg import UniMessage, Image
content = lambda message: handlers._content(UniMessage.of(message, adapter="WebChat"))
assert content(Message("a  b")) != content(Message("a b"))
assert content(Message(chr(0xff21))) != content(Message("A"))
split = Message([Segment.text("a"), Segment.text("b")])
assert content(split) == content(Message("ab"))
first, second = Message(Segment.image("first")), Message(Segment.image("second"))
assert content(first) != content(second)
assert handlers._content(UniMessage(Image())) is None
assert content(Message(Segment("reply", {"id": "1"}))) is None
from nonebot.adapters.onebot.v11 import Message as OBMessage, MessageSegment as OBPart
native = lambda data: handlers._content(
    UniMessage.of(OBMessage(OBPart("image", data)), adapter="OneBot V11")
)
assert native({"file":"a", "url":"old"}) == native({"file":"a", "url":"new"})
assert handlers._content(UniMessage(Image(url="https://example.com/same"))) is None
assert native({"file":"a"}) != native({"file":"b"})
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def prepare(root, *, onebot=False, blocked=False) -> None:
    saved = config.initialize(root / "data/config.yaml")
    set_extension_config(
        saved,
        root,
        config.Target(section="plugins", module="apeiria.plugins.repeater"),
        {
            "repeater": {
                "probability": 1,
                "threshold": 2,
                "cooldown": 0,
                "allowlist": ["webchat:demo", "onebot:300"],
                "blocklist": ["webchat:demo"] if blocked else [],
            }
        },
    )
    if onebot:
        set_extension_config(
            saved,
            root,
            config.Target(section="adapters", module="nonebot.adapters.onebot.v11"),
            {},
        )
        saved.config.nonebot["api_timeout"] = 1
    config.save(
        saved.config, root / "data/config.yaml", expected_revision=saved.revision
    )
    db.initialize(root / "data/apeiria.db")
    set_password(root / "data/admin.json", "admin", "password", create=True)


@pytest.mark.parametrize("blocked", [False, True])
def test_native_webchat_single_sender_does_not_trigger_multiplayer_repeating(
    tmp_path, native_server, blocked
) -> None:
    prepare(tmp_path, blocked=blocked)
    with native_server(tmp_path) as address, httpx.Client(base_url=address) as client:
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "password"}
        ).raise_for_status()
        for group in ("demo", "other"):
            client.post(
                "/api/webchat/conversations",
                json={"id": group, "name": group, "kind": "group"},
            ).raise_for_status()
        for user in ("alice", "bob"):
            client.post(
                "/api/webchat/conversations", json={"id": user, "name": user}
            ).raise_for_status()

        def send(user, text, group="demo") -> int:
            body = {
                "text": text,
                "request_id": str(uuid4()),
                "conversation_id": group or user,
            }
            response = client.post("/api/webchat/send", json=body)
            response.raise_for_status()
            identity = response.json()["message"]["id"]
            deadline = time.monotonic() + 5
            while dispatch_status(client, identity) != "processed":
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert (
                client.post("/api/webchat/send", json=body).json()["message"]["id"]
                == identity
            )
            return response.json()["message"]["channel_id"]

        send("alice", "[CQ:at,qq=all]")
        send("alice", "[CQ:at,qq=all]")
        channel = send("bob", "[CQ:at,qq=all]")
        send("alice", "[CQ:at,qq=all]")
        # Unsupported scopes and private messages cannot influence this group.
        other = send("alice", "x", "other")
        send("bob", "x", "other")
        private = send("alice", "private", None)
        send("alice", "private", None)
        send("alice", "new")
        send("bob", "new")
        history = client.get(
            "/api/messages/history", params={"channel_id": channel}
        ).json()
        assert not any(m["direction"] == "out" for m in history)
        for identity in (other, private):
            assert not any(
                m["direction"] == "out"
                for m in client.get(
                    "/api/messages/history", params={"channel_id": identity}
                ).json()
            )
        schema = client.get("/api/config").json()
        assert "Consecutive matching messages" in str(schema)
    # Native restart clears rounds; a new first message cannot inherit a count.
    with native_server(tmp_path) as address, httpx.Client(base_url=address) as client:
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "password"}
        ).raise_for_status()
        channel = send("alice", "new")
        history = client.get(
            "/api/messages/history", params={"channel_id": channel}
        ).json()
        assert not any(m["direction"] == "out" for m in history)


def test_native_onebot_round_send_failure_is_not_retried(
    tmp_path, native_server
) -> None:
    prepare(tmp_path, onebot=True)
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins/observer.py").write_text("""
from pathlib import Path
from nonebot.message import event_postprocessor
from nonebot.adapters import Event
@event_postprocessor
async def observe(event: Event):
    Path(f"seen-{event.time}").touch()
""")
    with (
        native_server(tmp_path) as address,
        connect(
            address.replace("http", "ws") + "/onebot/v11/ws",
            additional_headers={"X-Self-ID": "100"},
            open_timeout=5,
        ) as peer,
    ):

        def send(identity, user, file="same", group=300) -> None:
            body = {
                "time": identity,
                "self_id": 100,
                "post_type": "message",
                "message_type": "group",
                "sub_type": "normal",
                "user_id": user,
                "group_id": group,
                "message_id": identity,
                "message": [
                    {"type": "at", "data": {"qq": "100"}},
                    {
                        "type": "image",
                        "data": {
                            "file": file,
                            "url": f"https://example.com/{identity}",
                        },
                    },
                ],
                "raw_message": "image",
                "font": 0,
                "sender": {"user_id": user},
            }
            peer.send(json.dumps(body))

        def wait(identity) -> None:
            deadline = time.monotonic() + 5
            while not (tmp_path / f"seen-{identity}").exists():
                assert time.monotonic() < deadline
                time.sleep(0.01)

        def respond(action=None, *, failed=False) -> dict:
            if action is None:
                action = json.loads(peer.recv(timeout=5))
            assert action["action"] == "send_msg", action
            peer.send(
                json.dumps(
                    {
                        "status": "failed" if failed else "ok",
                        "retcode": 100 if failed else 0,
                        "data": {"message_id": 900},
                        "echo": action["echo"],
                    }
                )
            )
            return action

        send(1, 200)
        wait(1)
        send(2, 201)
        action = json.loads(peer.recv(timeout=5))
        # Hold the first API response while the next event finishes processing.
        send(3, 200)
        wait(3)
        respond(action, failed=True)
        assert action["params"]["group_id"] == 300
        assert action["params"]["message"][0] == {"type": "at", "data": {"qq": "100"}}
        assert action["params"]["message"][1]["data"]["url"] == "https://example.com/2"
        wait(2)
        send(4, 100, "different")
        wait_for_outgoing_event(tmp_path / "data/apeiria.db", "4", sender="100")
        send(5, 201)
        wait(5)
        send(6, 200, "new")
        wait(6)
        send(7, 201, "new")
        uncertain = json.loads(peer.recv(timeout=5))
        assert uncertain["action"] == "send_msg"
        wait(7)  # No API response: the configured native API timeout expires.
        send(8, 200, "new")
        wait(8)  # Unknown effects retain the claim too.
        send(9, 200, "final")
        wait(9)
        send(10, 201, "final")
        respond()
        wait(10)
        assert not (tmp_path / "seen-4").exists()


def test_satori_channel_rounds_keep_parent_platform_and_native_message() -> None:
    """Exercise real Satori events and sends with only the HTTP effect replaced."""
    script = """
import asyncio
import nonebot
nonebot.init(
    driver="~fastapi+~httpx+~websockets",
    repeater={"probability":1,"threshold":2,"cooldown":0}
)
from nonebot.adapters.satori import Adapter, Bot
from nonebot.adapters.satori.config import ClientInfo
from nonebot.adapters.satori.event import MessageCreatedEvent
from nonebot.adapters.satori.models import Login
nonebot.get_driver().register_adapter(Adapter)
assert nonebot.load_plugin("apeiria.plugins.repeater")
from apeiria.plugins.repeater import config, handlers, rounds as policy
from apeiria.plugins import address
sent = []
class RecordingBot(Bot):
    "Capture the native HTTP boundary without connecting a remote account."

    async def _request(self, request):
        "Record a native request and return a platform message identity."
        sent.append((self.platform, request.json))
        return [{"id":str(len(sent)),"content":"sent"}]

def bot(platform):
    "Construct a real Satori Bot with one explicit login identity."
    return RecordingBot(nonebot.get_adapter(Adapter), "bot",
        Login(platform=platform, user={"id":"bot"}), ClientInfo(port=1), [])

def event(sender, parent="guild-a", platform="discord", content="same", direct=False):
    "Parse the native payload while retaining its guild and platform."
    return MessageCreatedEvent.model_validate({
        "type":"message-created", "timestamp":1000,
        "login":{"platform":platform,"user":{"id":"bot"}},
        "channel":{"id":"room","type":1 if direct else 0,"parent_id":parent},
        "guild":{"id":parent}, "user":{"id":sender},
        "message":{"id":str(len(sent)),"content":content},
    })

async def main():
    "Exercise native dispatch, isolated rounds and the actual native send path."
    first, second = bot("discord"), bot("telegram")
    from nonebot_plugin_alconna.uniseg import get_target
    target = get_target(event("alice"), first)
    assert address.scope(first, target) == "satori.discord:channel:guild-a/room"
    from types import SimpleNamespace
    from nonebot_plugin_alconna.uniseg import Target
    assert address.scope(
        SimpleNamespace(type="OneBot V11"), Target("300")
    ) == "onebot:300"
    assert address.scope(
        SimpleNamespace(type="OneBot V12"), Target("300")
    ) == "onebot.v12:300"
    await first.handle_event(event("alice"))
    await first.handle_event(event("bob", parent="guild-b"))
    await second.handle_event(event("bob", platform="telegram"))
    assert sent == []
    await first.handle_event(event("bot"))
    assert sent == [], "self-account echoes must not advance a round"
    await first.handle_event(event("bob"))
    assert sent == [("discord", {"channel_id":"room","content":"same"})]
    await first.handle_event(event("alice"))
    assert len(sent) == 1
    await second.handle_event(event("alice",platform="telegram"))
    assert len(sent) == 2 and sent[-1][0] == "telegram"
    await first.handle_event(event("alice",parent="guild-b"))
    assert len(sent) == 3
    await first.handle_event(event("alice",direct=True,content="private"))
    await first.handle_event(event("bob",direct=True,content="private"))
    assert len(sent) == 3
asyncio.run(main())
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
