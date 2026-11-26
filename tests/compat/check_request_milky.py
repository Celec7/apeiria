"""Exercise copied Milky request rounds using real native SDK dispatch."""

import shutil
import subprocess
import sys
from pathlib import Path


def test_milky_friend_automation(tmp_path) -> None:
    """Approve fresh rounds silently and never substitute the latest UID request."""
    folder = tmp_path / "plugins/simple_requests"
    shutil.copytree(
        Path(__file__).parents[2] / "apeiria/plugins/requests",
        folder,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    script = """import json
from pathlib import Path
import sqlite3
import sys
import time
import nonebot
from starlette.testclient import TestClient
root = Path(sys.argv[1])
sys.path.insert(0, str(root / "plugins"))
nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets",
    localstore_data_dir=root / "data", superusers={"milky:900", "milky:901"},
    requests={"auto_approve": True})
from nonebot.adapters.milky import Adapter, Bot
from nonebot.adapters.milky.config import ClientInfo
from nonebot.adapters.milky.event import (
    FriendRequestEvent, GroupJoinRequestEvent, GroupInvitedJoinRequestEvent,
    GroupInvitationEvent, MessageEvent,
)
from nonebot.drivers import Response
nonebot.get_driver().register_adapter(Adapter)
adapter = nonebot.get_adapter(Adapter)
bot = Bot(adapter, "100", ClientInfo(port=1))
records = []
round_time = int(time.time())
control = {}
sequence = 1
sent = {}
async def request(value):
    "Control HTTP only, preserving native parameters, exceptions and result models."
    global sequence
    api = value.url.path.rsplit("/", 1)[-1]
    data = json.loads(value.content)
    records.append((api, data))
    if api == "get_friend_requests":
        filtered = control.get("filtered", False)
        result = {"requests": [] if data["is_filtered"] != filtered else [{
            "time": round_time + control.get("replacement", 0),
            "initiator_id": 200, "initiator_uid": "uid-200",
            "target_user_id": 100, "target_user_uid": "uid-100",
            "state": control.get("state", "pending"),
            "comment": "hello", "via": "search",
            "is_filtered": control.get("filtered", False)}]}
    elif api in {"accept_friend_request", "reject_friend_request"}:
        expected = {"initiator_uid": "uid-200",
                    "is_filtered": control.get("filtered", False)}
        if api == "reject_friend_request":
            expected["reason"] = "暂不添加"
        assert data == expected, data
        if control.get("lost"):
            raise TimeoutError("response lost")
        if control.get("failed"):
            return Response(200, content=json.dumps({"status": "failed",
                "retcode": 100, "message": "refused", "data": {}}))
        result = {}
    elif api == "send_private_message":
        assert data["user_id"] in (900, 901)
        sequence += 1
        sent[sequence] = (data["user_id"], data["message"])
        result = {"message_seq": sequence, "time": round_time}
    elif api == "get_message":
        target, message = sent[data["message_seq"]]
        assert data["peer_id"] == target
        result = {"message": {"message_scene": "friend", "peer_id": target,
            "message_seq": data["message_seq"], "sender_id": 100, "time": round_time,
            "segments": message}}
    elif api in {"accept_group_request", "accept_group_invitation"}:
        result = {}
    elif api == "get_user_profile":
        return Response(200, content=json.dumps({"status": "failed",
            "retcode": 100, "message": "no profile", "data": {}}))
    else:
        raise AssertionError(api)
    return Response(200, content=json.dumps({"status": "ok", "retcode": 0,
                                            "data": result}))
adapter.request = request
assert nonebot.load_plugin("simple_requests")
assert "apeiria.plugins.requests" not in sys.modules
def event():
    "Validate the native friend request without an invented protocol flag."
    return FriendRequestEvent.model_validate({"self_id": 100, "time": round_time,
        "data": {"initiator_id": 200, "initiator_uid": "uid-200",
                 "comment": "hello", "via": "search"}})
def values():
    "Read committed records from this plugin's actual SQLite file."
    with sqlite3.connect(root / "data/simple_requests/requests.sqlite3") as connection:
        return [json.loads(row[0]) for row in connection.execute(
            "SELECT value FROM requests ORDER BY rowid")]
def quoted(message, identity, text):
    "Build a fresh real native private reply with an explicit command identity."
    return MessageEvent.model_validate({"self_id": 100, "time": round_time,
        "data": {"message_scene": "friend", "peer_id": 900,
            "sender_id": 900, "message_seq": identity,
            "time": round_time, "segments": [
                {"type": "reply", "data": {"message_seq": message}},
                {"type": "text", "data": {"text": text}}]}}).convert()
with TestClient(nonebot.get_driver().server_app) as client:
    client.portal.call(adapter.bot_connect, bot)
    try:
        client.portal.call(bot.handle_event, event())
        assert [api for api, _ in records] == ["get_friend_requests"] * 2 + [
            "accept_friend_request"], records
        assert values()[0]["state"] == "approved"
        original = values()[0]["id"]
        records.clear()
        client.portal.call(bot.handle_event, event())
        assert records == [] and len(values()) == 1
        round_time += 1
        client.portal.call(bot.handle_event, event())
        assert values()[1]["id"] != original
        assert values()[1]["state"] == "approved"
        for failure in ("failed", "lost", "replacement"):
            records.clear()
            control.clear()
            control[failure] = 1
            round_time += 1
            client.portal.call(bot.handle_event, event())
            row = values()[-1]
            assert row["state"] == ("unknown" if failure == "lost" else "failed"), row
            assert sum(api == "accept_friend_request" for api, _ in records) == (
                0 if failure == "replacement" else 1), records
            assert sum(api == "send_private_message"
                       for api, _ in records) == 2, records
            records.clear()
            client.portal.call(bot.handle_event, event())
            assert records == [], records
        for disposition in ("accepted", "rejected"):
            control.clear()
            control["state"] = disposition
            round_time += 1
            records.clear()
            client.portal.call(bot.handle_event, event())
            row = values()[-1]
            expected = "approved" if disposition == "accepted" else "rejected"
            assert row["state"] == expected, row
            assert not any(api.startswith("accept_") for api, _ in records), records
            assert row["actor"] == "平台", row
            assert sum(api == "send_private_message" for api, _ in records) == (
                0 if disposition == "accepted" else 2), records
        control.clear()
        control["filtered"] = True
        round_time += 1
        records.clear()
        client.portal.call(bot.handle_event, event())
        assert values()[-1]["state"] == "approved", values()[-1]
        assert [api for api, _ in records] == ["get_friend_requests"] * 2 + [
            "accept_friend_request"], records
        control.clear()
        round_time -= 8 * 24 * 3600
        records.clear()
        client.portal.call(bot.handle_event, event())
        row = values()[-1]
        assert row["state"] == "pending" and not row["automatic"], row
        assert not any(api.startswith("accept_") for api, _ in records), records
        assert sum(api == "get_friend_requests" for api, _ in records) == 2
        assert sum(api == "send_private_message" for api, _ in records) == 2
        quote = next(identity for identity, (target, _) in sent.items()
                     if target == 900 and row["id"][:7] in str(sent[identity]))
        records.clear()
        client.portal.call(bot.handle_event, quoted(quote, 9000, "拒绝 暂不添加"))
        assert values()[-1]["state"] == "rejected", values()[-1]
        assert sum(api == "reject_friend_request" for api, _ in records) == 1, records
        assert sum(api == "send_private_message" for api, _ in records) == 2, records
        control["state"] = "accepted"
        count = len(values())
        round_time += 1
        records.clear()
        client.portal.call(bot.handle_event, event())
        assert len(values()) == count, values()
        assert [api for api, _ in records] == ["get_friend_requests"] * 2, records
        round_time = int(time.time())
        control.clear()
        cases = [
            (GroupJoinRequestEvent,
             {"group_id": 300, "notification_seq": 70, "initiator_id": 200,
              "is_filtered": True, "comment": "hello"},
             "accept_group_request",
             {"group_id": 300, "notification_seq": 70,
              "notification_type": "join_request", "is_filtered": True}),
            (GroupInvitedJoinRequestEvent,
             {"group_id": 300, "notification_seq": 71, "initiator_id": 200,
              "target_user_id": 201},
             "accept_group_request",
             {"group_id": 300, "notification_seq": 71,
              "notification_type": "invited_join_request", "is_filtered": False}),
            (GroupInvitationEvent,
             {"group_id": 300, "invitation_seq": 72, "initiator_id": 200},
             "accept_group_invitation", {"group_id": 300, "invitation_seq": 72}),
        ]
        for index, (event_class, data, action, expected) in enumerate(cases):
            records.clear()
            native = event_class.model_validate({
                "time": round_time, "self_id": 100, "data": data})
            client.portal.call(bot.handle_event, native)
            row = values()[-1]
            assert row["state"] == "pending", row
            assert not any(api.startswith("accept_") for api, _ in records), records
            assert sum(api == "send_private_message"
                       for api, _ in records) == 2, records
            if event_class is GroupJoinRequestEvent:
                count = len(values())
                records.clear()
                repeated = event_class.model_validate({
                    "time": round_time, "self_id": 100,
                    "data": {**data, "is_filtered": False}})
                client.portal.call(bot.handle_event, repeated)
                assert len(values()) == count, values()
                assert records == [], records
            database = root / "data/simple_requests/requests.sqlite3"
            with sqlite3.connect(database) as connection:
                notices = [json.loads(value[0]) for value in connection.execute(
                    "SELECT value FROM notices WHERE request_id=?", (row["id"],))]
            first = next(value for value in notices if value["target"] == "900")
            quote = int(first["messages"][0])
            records.clear()
            client.portal.call(bot.handle_event, quoted(quote, 1000 + index, "同意"))
            approvals = [body for api, body in records if api == action]
            assert approvals == [expected], records
            assert values()[-1]["state"] == "approved", values()[-1]
            results = [body for api, body in records if api == "send_private_message"]
            assert {body["user_id"] for body in results} == {900, 901}, records
            assert len(results) == 2, records
            assert all("已同意" in str(body["message"]) for body in results)
            records.clear()
            client.portal.call(bot.handle_event, quoted(quote, 1000 + index, "同意"))
            assert not any(api.startswith("accept_") for api, _ in records), records
            assert sum(api == "send_private_message"
                       for api, _ in records) == 1, records
    finally:
        client.portal.call(adapter.bot_disconnect, bot)
assert not (root / "data/apeiria.db").exists()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
