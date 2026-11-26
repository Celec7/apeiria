"""Exercise help image delivery through a native platform adapter."""

import base64
import json

from websockets.sync.client import connect

from apeiria import config, db
from apeiria.admin import set_password
from tests.support.config_fixtures import set_extension_config


def test_help_image_through_onebot_v11(tmp_path, native_server) -> None:
    """A OneBot client receives an actual PNG in the native image segment."""
    snapshot = config.initialize(tmp_path / "data/config.yaml")
    set_extension_config(
        snapshot,
        tmp_path,
        config.Target(section="adapters", module="nonebot.adapters.onebot.v11"),
        {},
    )
    config.save(
        snapshot.config,
        tmp_path / "data/config.yaml",
        expected_revision=snapshot.revision,
    )
    db.initialize(tmp_path / "data/apeiria.db")
    set_password(tmp_path / "data/admin.json", "admin", "password", create=True)
    with native_server(tmp_path) as address:
        url = address.replace("http", "ws") + "/onebot/v11/ws"
        with connect(url, additional_headers={"X-Self-ID": "100"}) as peer:
            peer.send(
                json.dumps(
                    {
                        "time": 1,
                        "self_id": 100,
                        "post_type": "message",
                        "message_type": "private",
                        "sub_type": "friend",
                        "message_id": 1,
                        "user_id": 900,
                        "message": [{"type": "text", "data": {"text": "/help"}}],
                        "raw_message": "/help",
                        "font": 0,
                        "sender": {"user_id": 900},
                    }
                )
            )
            message = json.loads(peer.recv(timeout=10))
            assert message["action"] == "send_msg"
            image = next(
                segment
                for segment in message["params"]["message"]
                if segment["type"] == "image"
            )
            encoded = image["data"]["file"].removeprefix("base64://")
            assert base64.b64decode(encoded).startswith(b"\x89PNG\r\n\x1a\n")
            peer.send(
                json.dumps(
                    {
                        "status": "ok",
                        "retcode": 0,
                        "data": {"message_id": 2},
                        "echo": message["echo"],
                    }
                )
            )
