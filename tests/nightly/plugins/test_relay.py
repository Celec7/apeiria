"""Verify native relay routing, attachment preservation and conservative feedback."""

import base64
import json
import subprocess
import sys
import time
from uuid import uuid4

import httpx
from websockets.sync.client import connect

from apeiria import config, db
from apeiria.admin import set_password
from tests.support.config_fixtures import set_extension_config
from tests.support.webchat import dispatch_status


def test_onebot_relay_targets_require_protocol_identity() -> None:
    """Reject a protocol-family alias that cannot select a unique Adapter."""
    script = """
import nonebot
nonebot.init(_env_file=())
from pydantic import ValidationError
from apeiria.plugins.relay.config import Target
try:
    Target(platform="onebot", user="900")
except ValidationError:
    pass
else:
    raise AssertionError("ambiguous OneBot target was accepted")
"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def prepare(root, *, targets=(), count=3, onebot=False) -> None:
    saved = config.initialize(root / "data/config.yaml")
    set_extension_config(
        saved,
        root,
        config.Target(section="plugins", module="apeiria.plugins.relay"),
        {"relay": {"targets": targets, "count": count, "prefix": "留言"}},
    )
    saved.config.nonebot["superusers"] = [
        "webchat:owner",
        "onebot.v11:900",
        "satori.discord:ignored",
    ]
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


def login(client) -> None:
    client.post(
        "/api/auth/login", json={"username": "admin", "password": "password"}
    ).raise_for_status()


def user(client, identity) -> dict:
    result = client.post(
        "/api/webchat/conversations", json={"id": identity, "name": identity}
    )
    result.raise_for_status()
    return result.json()


def send(
    client, text, *, user="alice", attachments=(), request=None
) -> tuple[dict, list[dict]]:
    body = {
        "text": text,
        "attachments": attachments,
        "request_id": request or str(uuid4()),
        "conversation_id": user,
    }
    response = client.post("/api/webchat/send", json=body)
    response.raise_for_status()
    message = response.json()["message"]
    deadline = time.monotonic() + 8
    while dispatch_status(client, message["id"]) != "processed":
        assert time.monotonic() < deadline
        time.sleep(0.01)
    history = client.get(
        "/api/messages/history",
        params={"channel_id": message["channel_id"], "after": message["id"]},
    ).json()
    return message, [entry for entry in history if entry["direction"] == "out"]


def test_admission_clock_capacity_and_scoped_default_targets() -> None:
    script = """
from unittest.mock import patch
from types import SimpleNamespace
import nonebot
nonebot.init()
assert nonebot.load_plugin("apeiria.plugins.relay")
from apeiria.plugins.relay import config, delivery, limits, routing
from apeiria.superusers.service import Superusers
options = config.Options(count=2, window=10)
limit = limits.Limit()
with patch.object(limits.time, "monotonic", return_value=0) as clock:
    assert limit.claim(("onebot", "100"), options)
    assert limit.claim(("onebot", "100"), options)
    assert not limit.claim(("onebot", "100"), options)
    assert limit.claim(("webchat", "100"), options)
    clock.return_value = 10
    assert limit.claim(("onebot", "100"), options)
    with patch.object(limits, "MAX_USERS", 1):
        assert not limit.claim(("webchat", "other"), options)
        assert limit.claim(("webchat", "other"), config.Options(count=0))
    assert limit.claim(("onebot", "huge"), config.Options(window=1e300))
authority = Superusers(["onebot.v11:900", "onebot.v11:0902", "onebot.v11:+903",
                        "onebot.v11:notnumeric", "satori.discord:owner",
                        "satori.discord:explicit", "satori.telegram:foreign"])
source = SimpleNamespace(type="OneBot V11", self_id="100")
other = SimpleNamespace(type="OneBot V11", self_id="101")
with patch.object(nonebot, "get_bots", return_value={"100":source, "101":other}):
    targets = routing._targets(source, config.Options(), authority)
    assert {target.user for target in targets} == {"900"}
    assert targets[0].bot is source
    target = config.Target(platform="onebot.v11", user="900", bot="101")
    assert (
        routing._targets(source, config.Options(targets=[target]), authority)[0].bot
        is other
    )
    web = SimpleNamespace(type="WebChat", self_id="webchat")
    try:
        routing._targets(
            web,
            config.Options(
                targets=[config.Target(platform="onebot.v11", user="900")]
            ),
            authority,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("ambiguous cross-platform Bot was chosen")
satori = SimpleNamespace(type="Satori", platform="discord", self_id="discord:bot")
with patch.object(nonebot, "get_bots", return_value={"discord:bot":satori}):
    recipients = routing._targets(satori, config.Options(), authority)
    assert {item.user for item in recipients} == {"owner", "explicit"}
assert "已发送" in delivery._summary(["sent", "sent"])
assert "失败" in delivery._summary(["failed"])
assert "勿重复整条传话" in delivery._summary(["sent", "failed"])
assert "未确认 1" in delivery._summary(["sent", "unknown"])
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_satori_source_uses_event_names_and_preserves_ids() -> None:
    """Use present member, guild and channel names without profile requests."""
    script = """
import nonebot
nonebot.init(driver="~fastapi+~httpx+~websockets")
from nonebot.adapters.satori import Adapter, Bot
from nonebot.adapters.satori.config import ClientInfo
from nonebot.adapters.satori.event import MessageCreatedEvent
from nonebot.adapters.satori.models import Login
nonebot.get_driver().register_adapter(Adapter)
assert nonebot.load_plugin("apeiria.plugins.relay")
from nonebot_plugin_alconna.uniseg import get_target
from apeiria.plugins.relay.source import describe
bot = Bot(nonebot.get_adapter(Adapter), "bot",
    Login(platform="discord",user={"id":"bot"}), ClientInfo(port=1), [])
event = MessageCreatedEvent.model_validate({
    "type":"message-created", "timestamp":1000,
    "login":{"platform":"discord","user":{"id":"bot"}},
    "channel":{"id":"room","name":"讨论","type":0,"parent_id":"guild"},
    "guild":{"id":"guild","name":"社区"},
    "member":{"nick":"小明"}, "user":{"id":"alice","name":"Alice"},
    "message":{"id":"input","content":"/传话 hello"}})
text = describe(bot, event, get_target(event, bot))
for value in ("社区", "guild", "讨论", "room", "小明", "alice"):
    assert value in text, text
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_webchat_relay_native_private_api_files_rate_and_retry(
    tmp_path, native_server
) -> None:
    prepare(tmp_path, count=2)
    with (
        native_server(tmp_path) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        login(client)
        owner = user(client, "owner")
        user(client, "alice")
        assert "请在命令后" in send(client, "/传话")[1][0]["text"]
        uploaded = client.post(
            "/api/attachments", params={"name": "letter.txt"}, content=b"file bytes"
        ).json()
        request = str(uuid4())
        original, feedback = send(
            client,
            "/传话 [CQ:at,qq=all]",
            attachments=[uploaded["id"]],
            request=request,
        )
        assert "成功 1" in feedback[0]["text"]
        history = client.get(
            "/api/messages/history", params={"channel_id": owner["channel_id"]}
        ).json()
        assert len(history) == 1
        delivered = history[0]
        assert (
            "用户 alice" in delivered["text"] and "[CQ:at,qq=all]" in delivered["text"]
        )
        files = [part for part in delivered["segments"] if part["type"] != "text"]
        assert [part["type"] for part in files] == ["file"]
        assert files[0]["data"]["id"] == uploaded["id"]
        repeated, _ = send(
            client,
            "/传话 [CQ:at,qq=all]",
            attachments=[uploaded["id"]],
            request=request,
        )
        assert repeated["id"] == original["id"]
        assert (
            len(
                client.get(
                    "/api/messages/history", params={"channel_id": owner["channel_id"]}
                ).json()
            )
            == 1
        )
        assert "成功 1" in send(client, "/feedback second")[1][0]["text"]
        assert "传话太快" in send(client, "/传话 third")[1][0]["text"]
        assert "Sliding admission window" in str(client.get("/api/config").json())


def test_webchat_missing_target_is_partial_failure_and_attempt_consumes_limit(
    tmp_path, native_server
) -> None:
    prepare(
        tmp_path,
        targets=[
            {"platform": "webchat", "user": "owner"},
            {"platform": "webchat", "user": "missing"},
            {"platform": "webchat", "user": "owner"},
        ],
        count=1,
    )
    with (
        native_server(tmp_path) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        login(client)
        owner = user(client, "owner")
        user(client, "alice")
        # A group with the same identifier must not become a private recipient.
        group = client.post(
            "/api/webchat/conversations",
            json={"id": "missing", "name": "same ID", "kind": "group"},
        ).json()
        _, feedback = send(client, "/传话 once")
        assert "成功 1，失败 1，未确认 0" in feedback[0]["text"]
        assert "勿重复整条传话" in feedback[0]["text"]
        assert (
            client.get(
                "/api/messages/history", params={"channel_id": group["channel_id"]}
            ).json()
            == []
        )
        assert "传话太快" in send(client, "/传话 twice")[1][0]["text"]
        assert (
            len(
                client.get(
                    "/api/messages/history", params={"channel_id": owner["channel_id"]}
                ).json()
            )
            == 1
        )
        assert not any(
            entry["id"] == "missing" and entry["kind"] == "private"
            for entry in client.get("/api/webchat/conversations").json()
        )


def test_cross_platform_text_routing_unknown_delivery_and_media_preflight(
    tmp_path, native_server
) -> None:
    prepare(
        tmp_path,
        targets=[
            {"platform": "webchat", "user": "owner"},
            {"platform": "onebot.v11", "user": "900", "bot": "100"},
        ],
        count=3,
        onebot=True,
    )
    with (
        native_server(tmp_path) as address,
        httpx.Client(base_url=address, timeout=5) as client,
        connect(
            address.replace("http", "ws") + "/onebot/v11/ws",
            additional_headers={"X-Self-ID": "100"},
            open_timeout=5,
        ) as peer,
    ):
        login(client)
        owner = user(client, "owner")
        user(client, "alice")
        upload = client.post(
            "/api/attachments", params={"name": "file.txt"}, content=b"hello"
        ).json()
        assert (
            "正文准备失败，未开始目标消息发送"
            in send(client, "/传话 rich", attachments=[upload["id"]])[1][0]["text"]
        )
        assert (
            client.get(
                "/api/messages/history", params={"channel_id": owner["channel_id"]}
            ).json()
            == []
        )
        # The async HTTP admission leaves us free to control the OneBot API response.
        body = {
            "text": "/传话 [CQ:at,qq=all]",
            "request_id": str(uuid4()),
            "conversation_id": "alice",
        }
        response = client.post("/api/webchat/send", json=body)
        response.raise_for_status()
        action = json.loads(peer.recv(timeout=5))
        assert action["action"] == "send_msg" and action["params"]["user_id"] == 900
        assert all(part["type"] == "text" for part in action["params"]["message"])
        assert "[CQ:at,qq=all]" in str(action["params"]["message"])
        # Do not respond: the native API timeout leaves this target unknown.
        identity = response.json()["message"]["id"]
        deadline = time.monotonic() + 5
        while dispatch_status(client, identity) != "processed":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        history = client.get(
            "/api/messages/history",
            params={
                "channel_id": response.json()["message"]["channel_id"],
                "after": identity,
            },
        ).json()
        assert "成功 1，失败 0，未确认 1" in history[-1]["text"]
        assert (
            client.post("/api/webchat/send", json=body).json()["message"]["id"]
            == identity
        )
        assert (
            len(
                client.get(
                    "/api/messages/history", params={"channel_id": owner["channel_id"]}
                ).json()
            )
            == 1
        )

        png = b"\x89PNG\r\n\x1a\nimage-content"
        image = client.post(
            "/api/attachments", params={"name": "image.png"}, content=png
        ).json()
        request = str(uuid4())
        client.post(
            "/api/webchat/send",
            json={
                "text": "/feedback image",
                "attachments": [image["id"]],
                "request_id": request,
                "conversation_id": "alice",
            },
        ).raise_for_status()
        delivery = json.loads(peer.recv(timeout=5))
        assert delivery["params"]["message_type"] == "private"
        parts = delivery["params"]["message"]
        picture = next(part for part in parts if part["type"] == "image")
        assert picture["data"]["file"].startswith("base64://")
        assert (
            base64.b64decode(picture["data"]["file"].removeprefix("base64://")) == png
        )
        assert image["id"] not in json.dumps(parts)
        peer.send(
            json.dumps(
                {
                    "status": "ok",
                    "retcode": 0,
                    "data": {"message_id": 901},
                    "echo": delivery["echo"],
                }
            )
        )
        _, feedback = send(
            client, "/feedback image", attachments=[image["id"]], request=request
        )
        assert "成功 2，失败 0，未确认 0" in feedback[-1]["text"]


def test_onebot_group_media_default_owners_and_concurrent_admission(
    tmp_path, native_server
) -> None:
    prepare(tmp_path, count=1, onebot=True)
    saved = config.load(tmp_path / "data/config.yaml")
    saved.config.nonebot["api_timeout"] = 5
    config.save(
        saved.config, tmp_path / "data/config.yaml", expected_revision=saved.revision
    )
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins/observer.py").write_text("""
from pathlib import Path
from nonebot.adapters import Event
from nonebot.message import event_postprocessor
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

        def send_event(identity) -> None:
            peer.send(
                json.dumps(
                    {
                        "time": identity,
                        "self_id": 100,
                        "post_type": "message",
                        "message_type": "group",
                        "sub_type": "normal",
                        "user_id": 200,
                        "group_id": 300,
                        "message_id": identity,
                        "message": [
                            {"type": "text", "data": {"text": "/传话 image"}},
                            {
                                "type": "image",
                                "data": {
                                    "file": "native-image",
                                    "url": "https://example.com/picture",
                                },
                            },
                        ],
                        "raw_message": "/传话 image",
                        "font": 0,
                        "sender": {"user_id": 200, "nickname": "小明"},
                    }
                )
            )

        def respond(action, identity) -> None:
            peer.send(
                json.dumps(
                    {
                        "status": "ok",
                        "retcode": 0,
                        "data": {"message_id": identity},
                        "echo": action["echo"],
                    }
                )
            )

        send_event(1)
        delivery = json.loads(peer.recv(timeout=5))
        assert delivery["action"] == "send_msg"
        assert delivery["params"]["user_id"] == 900
        assert delivery["params"]["message"][-1] == {
            "type": "image",
            "data": {"file": "native-image", "url": "https://example.com/picture"},
        }
        assert "群 300 用户 小明（200）" in str(delivery["params"]["message"])
        # The original effect remains pending while a second command is processed.
        send_event(2)
        limited = json.loads(peer.recv(timeout=5))
        assert limited["action"] == "send_msg"
        assert "传话太快" in str(limited["params"]["message"])
        respond(limited, 20)
        respond(
            delivery, 0
        )  # A native integer message ID of zero is still an identity.
        feedback = json.loads(peer.recv(timeout=5))
        assert feedback["action"] == "send_msg"
        assert "成功 1" in str(feedback["params"]["message"])
        respond(feedback, 21)
        deadline = time.monotonic() + 5
        while not all((tmp_path / f"seen-{identity}").exists() for identity in (1, 2)):
            assert time.monotonic() < deadline
            time.sleep(0.01)


def test_webchat_image_relay_uses_satori_content_and_explicit_bot(
    tmp_path, native_server
) -> None:
    """Export real uploaded content to Satori without forwarding a local file ID."""
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
    )
    prepare(
        tmp_path,
        targets=[{"platform": "satori.discord", "user": "owner", "bot": "discord:bot"}],
    )
    setup = """
import json
from pathlib import Path
from nonebot.adapters.satori import Adapter as SatoriAdapter, Bot as SatoriBot
from nonebot.adapters.satori.config import ClientInfo
from nonebot.adapters.satori.models import Login
driver.register_adapter(SatoriAdapter)
class RecordingBot(SatoriBot):
    'Keep native serialization while capturing only the remote HTTP boundary.'
    async def _request(self, request):
        'Record the requested platform and return a confirmed native result.'
        with Path("deliveries.jsonl").open("a") as stream:
            stream.write(json.dumps({"platform":self.platform,
                "path":request.url.path, "body":request.json}) + "\\n")
        if request.url.path.endswith("user.channel.create"):
            return {"id":"dm-owner", "type":1}
        return [{"id":"sent", "content":"delivered"}]
from nonebot import get_adapter
adapter = get_adapter(SatoriAdapter)
bots = [RecordingBot(adapter,"bot",Login(platform=platform,user={"id":"bot"}),
    ClientInfo(port=1),[]) for platform in ("discord","telegram")]
@driver.server_app.post("/_fixture_media_limit")
async def limit_fixture_media():
    'Lower the content budget without generating a large attachment fixture.'
    from apeiria.plugins.relay import media
    media.MAX_MEDIA_BYTES = 1
    return {"changed":True}
@driver.on_startup
async def connect_fixture_bots():
    'Connect native test Bots without a remote Satori service.'
    for bot in bots: adapter.bot_connect(bot)
@driver.on_shutdown
async def disconnect_fixture_bots():
    'Release only the native test Bot connections.'
    for bot in bots: adapter.bot_disconnect(bot)
"""
    with (
        native_server(tmp_path, setup=setup) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        login(client)
        user(client, "alice")
        uploaded = client.post(
            "/api/attachments", params={"name": "sample.png"}, content=png
        ).json()
        file = client.post(
            "/api/attachments", params={"name": "notes.txt"}, content=b"relay-file"
        ).json()
        attachment_ids = [uploaded["id"], file["id"]]
        request = str(uuid4())
        accepted, replies = send(
            client, "/feedback picture", attachments=attachment_ids, request=request
        )
        assert "成功 1，失败 0，未确认 0" in replies[-1]["text"]
        records = [
            json.loads(line)
            for line in (tmp_path / "deliveries.jsonl").read_text().splitlines()
        ]
        assert len(records) == 2
        assert all(entry["platform"] == "discord" for entry in records)
        assert records[0]["body"]["user_id"] == "owner"
        delivered = records[1]["body"]
        assert delivered["channel_id"] == "dm-owner"
        assert all(identity not in delivered["content"] for identity in attachment_ids)
        from nonebot.adapters.satori import Message
        from nonebot.adapters.satori.element import parse

        message = Message.from_satori_element(parse(delivered["content"]))
        image = next(part for part in message if part.type == "img")
        assert image.data["src"].startswith("data:image/png;base64,")
        assert base64.b64decode(image.data["src"].split(",", 1)[1]) == png
        forwarded_file = next(part for part in message if part.type == "file")
        assert (
            base64.b64decode(forwarded_file.data["src"].split(",", 1)[1])
            == b"relay-file"
        )
        retried, _ = send(
            client, "/feedback picture", attachments=attachment_ids, request=request
        )
        assert retried["id"] == accepted["id"]
        assert len((tmp_path / "deliveries.jsonl").read_text().splitlines()) == 2
        _, literal = send(client, "/feedback --help")
        assert "成功 1" in literal[-1]["text"]
        records = [
            json.loads(line)
            for line in (tmp_path / "deliveries.jsonl").read_text().splitlines()
        ]
        assert "--help" in records[-1]["body"]["content"]
        client.post("/_fixture_media_limit").raise_for_status()
        _, refused = send(client, "/feedback too big", attachments=[uploaded["id"]])
        assert "附件内容合计超过" in refused[-1]["text"]
        _, limited = send(client, "/feedback again", attachments=[uploaded["id"]])
        assert "传话太快" in limited[-1]["text"]
        assert len((tmp_path / "deliveries.jsonl").read_text().splitlines()) == len(
            records
        )
