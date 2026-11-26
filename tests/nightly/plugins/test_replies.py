"""Exercise validated reply rules through native WebChat and OneBot dispatch."""

import base64
import json
import subprocess
import sys
import time
from uuid import uuid4

import httpx
import yaml
from websockets.sync.client import connect

from apeiria import config, db
from apeiria.admin import set_password
from tests.support.config_fixtures import set_extension_config
from tests.support.messaging import wait_for_outgoing_event
from tests.support.webchat import dispatch_status

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jH1sAAAAASUVORK5CYII="
)


def rule(_identity, pattern, text, **options: object) -> dict:
    return {
        "match": pattern,
        "reply": text,
        **options,
    }


def prepare(root, rules, *, onebot=False) -> None:
    snapshot = config.initialize(root / "data/config.yaml")
    set_extension_config(
        snapshot,
        root,
        config.Target(section="plugins", module="apeiria.plugins.replies"),
        {},
    )
    snapshot.config.nonebot["localstore_data_dir"] = str(root / "data/plugin-data")
    folder = root / "data/plugin-data/replies/rules"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "main.yaml").write_text(yaml.safe_dump({"rules": rules}))
    if onebot:
        set_extension_config(
            snapshot,
            root,
            config.Target(section="adapters", module="nonebot.adapters.onebot.v11"),
            {},
        )
        snapshot.config.nonebot["api_timeout"] = 1
    config.save(
        snapshot.config, root / "data/config.yaml", expected_revision=snapshot.revision
    )
    db.initialize(root / "data/apeiria.db")
    set_password(root / "data/admin.json", "admin", "password", create=True)


def test_native_webchat_image_is_prepared_before_any_reply(
    tmp_path, native_server
) -> None:
    """Reloaded rules read replacements and never send incomplete image replies."""
    prepare(
        tmp_path,
        [
            {"match": "cat", "reply": {"text": "Look", "image": "images/cat.png"}},
            {"match": "group", "reply": "{group_name}"},
            {"match": "other", "reply": "still available"},
        ],
    )
    image = tmp_path / "data/plugin-data/replies/images/cat.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(PNG)
    with native_server(tmp_path) as address, httpx.Client(base_url=address) as client:
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "password"}
        ).raise_for_status()
        client.post(
            "/api/webchat/conversations", json={"id": "alice", "name": "Alice"}
        ).raise_for_status()

        def send(text: str, attachments: tuple[str, ...] = ()) -> list[dict]:
            result = client.post(
                "/api/webchat/send",
                json={
                    "text": text,
                    "request_id": str(uuid4()),
                    "conversation_id": "alice",
                    "attachments": list(attachments),
                },
            )
            result.raise_for_status()
            message = result.json()["message"]
            deadline = time.monotonic() + 5
            while dispatch_status(client, message["id"]) != "processed":
                assert time.monotonic() < deadline
                time.sleep(0.01)
            history = client.get(
                "/api/messages/history",
                params={"channel_id": message["channel_id"], "after": message["id"]},
            ).json()
            return [item for item in history if item["direction"] == "out"]

        result = send("cat")
        assert len(result) == 1 and result[0]["text"] == "Look"
        assert any(segment["type"] == "image" for segment in result[0]["segments"])
        uploaded = client.post(
            "/api/attachments", params={"name": "input.png"}, content=PNG
        ).json()
        assert send("cat", (uploaded["id"],))[0]["text"] == "Look"
        image.unlink()
        assert send("cat") == []
        assert send("group") == []
        assert send("other")[0]["text"] == "still available"
        image.write_bytes(PNG)
        assert send("cat")[0]["text"] == "Look"


def test_validated_matching_templates_and_probability_in_isolated_native_plugin(
    tmp_path,
) -> None:
    script = r"""
from unittest.mock import patch
from pydantic import ValidationError
from types import SimpleNamespace
import nonebot, sys
nonebot.init(localstore_data_dir=sys.argv[1])
assert nonebot.load_plugin("apeiria.plugins.replies")
from apeiria.plugins.replies import config, matching
from apeiria.plugins import address
from nonebot_plugin_alconna.uniseg import Target
bot = SimpleNamespace(type="Satori", platform="discord")
target = Target("room/one", parent_id="guild/a", channel=True, platform="discord")
assert address.scene(bot, target) == "satori.discord:channel:guild%2Fa/room%2Fone"
assert address.user(bot, target, "user/a") == "satori.discord:user:user%2Fa"
onebot = SimpleNamespace(type="OneBot V11")
assert address.scene(onebot, Target("123")) == "onebot:group:123"
assert address.scene(onebot, Target("123", private=True)) == "onebot:private:123"
for mode, text in [("full", "HELLO"), ("contains", "xHELLOx"),
                   ("start", "HELLOx"), ("end", "xHELLO")]:
    rule = config.Rule.model_validate({"match":{mode:"hello"},"reply":"ok"})
    assert matching.select(rule, text, to_me=False)
rule = config.Rule.model_validate({"match":{"regex":r"(?P<word>hi)(?P<optional>!)?"},
                                   "reply":"{word}"})
assert matching.select(rule, "HI", to_me=False) == ("HI", {"word":"HI"})
optional = config.Rule.model_validate({"match":{"regex":r"hi(?P<word>!)?"},
                                       "reply":"{word}"})
_, captures = matching.select(optional, "hi", to_me=False)
try: matching.render(optional.reply[0].text, captures)
except ValueError: pass
else: raise AssertionError("missing optional capture was silently rendered")
with patch.object(matching.random, "random", return_value=.5):
    assert matching.select(config.Rule.model_validate({"match":"hi","reply":"ok"}),
                           "hi", to_me=False)
    assert not matching.select(config.Rule.model_validate(
        {"match":"hi","reply":"ok","chance":0}), "hi", to_me=False)
    assert not matching.select(config.Rule.model_validate(
        {"match":"hi","reply":"ok","to_me":True}), "hi", to_me=False)
assert matching.render("{{{text}}}", {"text":"literal{other}"}) == "{literal{other}}"
for template, ctx in [("{missing}",{}), ("{text}{text}",{"text":"a"*40000})]:
    try: matching.render(template, ctx)
    except ValueError: pass
    else: raise AssertionError(template)
for item in [
    {"match":"", "reply":"ok"},
    {"match":{"regex":"("}, "reply":"ok"},
    {"match":"hi", "reply":"{unknown}"},
    {"match":"hi", "reply":"{text.__class__}"},
    {"match":"hi", "reply":[]},
    {"match":"hi", "reply":{"text":"ok","weight":float("inf")}},
]:
    try: config.Rule.model_validate(item)
    except ValidationError: pass
    else: raise AssertionError(item)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_native_webchat_rule_order_scope_propagation_and_startup_load(
    tmp_path, native_server
) -> None:
    rules = [
        rule(
            "greet",
            "hi",
            "hello {user_id} in {group_id}",
            scenes=["group"],
            groups=["webchat:group:demo", "webchat:group:blocked"],
            exclude_users=["webchat:user:blocked"],
        ),
        rule("private", "private", "private:{scene}", scenes=["private"], block=False),
        rule("never", "chance", "wrong", chance=0),
        rule("fallback", "chance", "fallback"),
        rule("disabled", "disabled", "wrong", enabled=False),
        rule(
            "addressed",
            "addressed",
            "matched canonical address",
            groups=["webchat:group:demo"],
            users=["webchat:user:demo"],
        ),
        rule(
            "addressed-private",
            "addressed-private",
            "matched private address",
            groups=["webchat:private:alice"],
            users=["webchat:user:alice"],
        ),
        rule(
            "capture",
            "unused",
            "{prefix}:{word}",
            match={"regex": "^say (?P<word>.+)$"},
            reply="match:{word}",
        ),
        rule("later", "hi", "wrong"),
    ]
    prepare(tmp_path, rules)
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins/tail.py").write_text("""
from nonebot import on_message
matcher = on_message(priority=20, block=False)
@matcher.handle()
async def tail():
    await matcher.send("tail")
""")
    with (
        native_server(tmp_path) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "password"}
        ).raise_for_status()
        for group in ("demo", "other", "blocked"):
            client.post(
                "/api/webchat/conversations",
                json={"id": group, "name": group, "kind": "group"},
            ).raise_for_status()
        for user in ("alice",):
            client.post(
                "/api/webchat/conversations", json={"id": user, "name": user}
            ).raise_for_status()

        def send(text, *, user="alice", group=None, request=None) -> list[str]:
            body = {
                "text": text,
                "request_id": request or str(uuid4()),
                "conversation_id": group or user,
            }
            result = client.post("/api/webchat/send", json=body)
            result.raise_for_status()
            message = result.json()["message"]
            deadline = time.monotonic() + 5
            while dispatch_status(client, message["id"]) != "processed":
                assert time.monotonic() < deadline
                time.sleep(0.01)
            history = client.get(
                "/api/messages/history",
                params={"channel_id": message["channel_id"], "after": message["id"]},
            ).json()
            return [item["text"] for item in history if item["direction"] == "out"]

        assert send(" HI ", group="demo") == ["hello demo in demo"]
        assert send("hi", group="other") == ["wrong"]
        assert send("hi", group="blocked") == ["wrong"]
        assert send("private") == ["private:private", "tail"]
        assert send("private", group="demo") == ["tail"]
        assert send("chance") == ["fallback"]
        assert send("disabled") == ["tail"]
        assert send("addressed", group="demo") == ["matched canonical address"]
        assert send("addressed", group="other") == ["tail"]
        assert send("addressed-private") == ["matched private address"]
        request = str(uuid4())
        assert send("say [CQ:at,qq=all]", request=request) == ["match:[CQ:at,qq=all]"]
        assert send("say [CQ:at,qq=all]", request=request) == ["match:[CQ:at,qq=all]"]
        rules[0]["reply"] = "changed"
        (tmp_path / "data/plugin-data/replies/rules/main.yaml").write_text(
            yaml.safe_dump({"rules": rules})
        )
        assert send("hi", group="demo") == ["hello demo in demo"]
    with (
        native_server(tmp_path) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "password"}
        ).raise_for_status()
        assert send("hi", group="demo") == ["changed"]


def test_native_onebot_templates_are_literal_and_failure_does_not_choose_another_rule(
    tmp_path, native_server
) -> None:
    rules = [
        rule(
            "first",
            "unused",
            "{word}",
            match={"regex": "^say (?P<word>.+)$"},
        ),
        rule("second", "unused", "wrong", match={"start": "say", "strip": False}),
    ]
    prepare(tmp_path, rules, onebot=True)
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

        def send(identity, user=200) -> None:
            peer.send(
                json.dumps(
                    {
                        "time": identity,
                        "self_id": 100,
                        "post_type": "message",
                        "message_type": "private",
                        "sub_type": "friend",
                        "message_id": identity,
                        "user_id": user,
                        "message": [
                            {"type": "text", "data": {"text": "say [CQ:at,qq=all]"}}
                        ],
                        "raw_message": "say [CQ:at,qq=all]",
                        "font": 0,
                        "sender": {"user_id": user},
                    }
                )
            )

        def wait(identity) -> None:
            deadline = time.monotonic() + 5
            while not (tmp_path / f"seen-{identity}").exists():
                assert time.monotonic() < deadline
                time.sleep(0.01)

        send(1)
        action = json.loads(peer.recv(timeout=5))
        assert action["action"] == "send_msg"
        assert action["params"]["message"] == [
            {"type": "text", "data": {"text": "[CQ:at,qq=all]"}}
        ]
        peer.send(
            json.dumps(
                {
                    "status": "failed",
                    "retcode": 100,
                    "data": None,
                    "echo": action["echo"],
                }
            )
        )
        wait(1)
        send(2, user=100)
        wait_for_outgoing_event(tmp_path / "data/apeiria.db", "2", sender="100")
        send(3)
        action = json.loads(peer.recv(timeout=5))
        assert action["params"]["message"][0]["data"]["text"] == "[CQ:at,qq=all]"
        wait(3)  # Lost API response times out without selecting the second rule.
        assert not (tmp_path / "seen-2").exists()


def test_satori_rules_scope_channels_users_and_preserve_literal_output(
    tmp_path,
) -> None:
    """Use native Satori contracts while replacing only the remote HTTP effect."""
    script = """
import asyncio
import nonebot
import sys
from pathlib import Path
import yaml
root = Path(sys.argv[1])
nonebot.init(driver="~fastapi+~httpx+~websockets", localstore_data_dir=root)
folder = root / "replies/rules"
folder.mkdir(parents=True)
(folder / "main.yaml").write_text(yaml.safe_dump({"rules": [
    {"scenes":["channel"],
     "groups":["satori.discord:channel:guild-a/room"],
     "exclude_users":["satori.discord:user:bob"],
     "match":{"regex":"^hi (?P<word>.+)$"},
     "reply":"{platform}|{scene}|{parent_id}|{scene_id}|{channel_id}|{user_name}|{word}"},
    {"scenes":["private"], "match":"literal", "reply":'<at id="all"/>'},
]}))
from nonebot.adapters.satori import Adapter, Bot, Message
from nonebot.adapters.satori.config import ClientInfo
from nonebot.adapters.satori.element import parse
from nonebot.adapters.satori.event import MessageCreatedEvent
from nonebot.adapters.satori.models import Login
nonebot.get_driver().register_adapter(Adapter)
assert nonebot.load_plugin("apeiria.plugins.replies")
sent = []
class RecordingBot(Bot):
    'Capture the native effect without a remote Satori service.'
    async def _request(self, request):
        'Return a confirmed message identity for the recorded native request.'
        sent.append(request.json)
        return [{"id":str(len(sent)),"content":"sent"}]

def bot(platform):
    'Bind a real Bot to one explicit native Satori login.'
    return RecordingBot(nonebot.get_adapter(Adapter), "bot",
        Login(platform=platform,user={"id":"bot"}), ClientInfo(port=1), [])

def event(user, parent="guild-a", content="hi test", direct=False):
    'Parse a real native message before adapter preprocessing and dispatch.'
    return MessageCreatedEvent.model_validate({
        "type":"message-created", "timestamp":1000,
        "login":{"platform":"discord","user":{"id":"bot"}},
        "channel":{"id":"room","type":1 if direct else 0,"parent_id":parent},
        "guild":{"id":parent}, "user":{"id":user,"name":"User"},
        "member":{"nick":"昵称"},
        "message":{"id":"input","content":content},
    })

async def main():
    'Check source filtering and literal sends through the native application path.'
    from apeiria.plugins.replies.rules import reload
    await reload()
    first, other = bot("discord"), bot("telegram")
    await first.handle_event(event("alice",parent="guild-b"))
    await first.handle_event(event("bob"))
    await first.handle_event(event("bot"))
    await other.handle_event(event("alice"))
    assert sent == []
    await first.handle_event(event("alice"))
    assert len(sent) == 1
    assert sent[0]["channel_id"] == "room"
    assert sent[0]["content"] == "satori.discord|channel|guild-a|room|room|昵称|test"
    await first.handle_event(event("alice",content="literal",direct=True))
    assert len(sent) == 2
    delivered = Message.from_satori_element(parse(sent[1]["content"]))
    assert all(part.is_text() for part in delivered)
    assert "".join(part.data["text"] for part in delivered) == '<at id="all"/>'
    assert sent[1]["content"] == '&lt;at id="all"/&gt;'
asyncio.run(main())
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
