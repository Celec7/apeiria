"""Verify native referenced deletion against platform authorship and permissions."""

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
from websockets.sync.client import connect

from apeiria import config, db
from apeiria.admin import set_password
from tests.support.config_fixtures import set_extension_config


@contextmanager
def connected(
    root, native_server, *, use_default_feedback=False, **options: object
) -> Iterator[tuple]:
    if not use_default_feedback:
        options.setdefault("feedback", "silent")
    saved = config.initialize(root / "data/config.yaml")
    saved.config.nonebot.update(
        superusers=["onebot.v11:900"], command_start=["!"], api_timeout=1
    )
    set_extension_config(
        saved,
        root,
        config.Target(section="adapters", module="nonebot.adapters.onebot.v11"),
        {},
    )
    set_extension_config(
        saved,
        root,
        config.Target(section="plugins", module="apeiria.plugins.revoke"),
        {"revoke": options},
    )
    config.save(
        saved.config, root / "data/config.yaml", expected_revision=saved.revision
    )
    db.initialize(root / "data/apeiria.db")
    set_password(root / "data/admin.json", "admin", "password", create=True)
    (root / "plugins").mkdir()
    (root / "plugins/echo.py").write_text("""
from pathlib import Path
from nonebot import on_command
from nonebot.adapters import Event
from nonebot.message import event_postprocessor
emit = on_command("emit", block=True)
@emit.handle()
async def reply():
    await emit.send("retained bot message")
@event_postprocessor
async def finished(event: Event):
    Path(f"seen-{event.time}").touch()
""")
    with (
        native_server(root) as address,
        httpx.Client(base_url=address, timeout=5) as client,
        connect(
            address.replace("http", "ws") + "/onebot/v11/ws",
            additional_headers={"X-Self-ID": "100"},
            open_timeout=5,
        ) as peer,
    ):
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "password"}
        ).raise_for_status()
        yield peer, client


def event(identity, text, *, user=200, role="member", group=300, reply=None) -> dict:
    parts = [{"type": "text", "data": {"text": text}}]
    if reply is not None:
        parts.insert(0, {"type": "reply", "data": {"id": str(reply)}})
    value = {
        "time": identity,
        "self_id": 100,
        "post_type": "message",
        "message_type": "group" if group is not None else "private",
        "sub_type": "normal" if group is not None else "friend",
        "message_id": identity,
        "user_id": user,
        "message": parts,
        "raw_message": text,
        "font": 0,
        "sender": {"user_id": user, "role": role},
    }
    if group is not None:
        value["group_id"] = group
    return value


def receive(peer, expected) -> dict:
    action = json.loads(peer.recv(timeout=5))
    assert action["action"] == expected, action
    return action


def respond(peer, action, data=None, *, failed=False) -> None:
    peer.send(
        json.dumps(
            {
                "status": "failed" if failed else "ok",
                "retcode": 100 if failed else 0,
                "data": data,
                "echo": action["echo"],
            }
        )
    )


def wait(root, identity) -> None:
    deadline = time.monotonic() + 5
    while not (root / f"seen-{identity}").exists():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def seed(peer, root, *, group=300, user=200) -> None:
    peer.send(json.dumps(event(1, "!emit", group=group, user=user)))
    action = receive(peer, "send_msg")
    respond(peer, action, {"message_id": 50})
    wait(root, 1)


def reference(peer, request, *, author=100, kind="group", extra=None) -> None:
    peer.send(json.dumps(request))
    lookup = receive(peer, "get_msg")
    respond(
        peer,
        lookup,
        {
            "time": 1,
            "message_type": kind,
            "message_id": request["message"][0]["data"]["id"],
            "real_id": 50,
            "sender": {"user_id": author},
            "message": "retained bot message",
            "group_id": request.get("group_id"),
            **(extra or {}),
        },
    )


def quiet(peer) -> None:
    # Call only after the event postprocessor proves there are no active handlers.
    with pytest.raises(TimeoutError):
        peer.recv(timeout=0.05)


def test_native_deletes_target_then_optional_trigger_and_keeps_history(
    tmp_path, native_server
) -> None:
    with connected(tmp_path, native_server, remove_trigger=True) as (peer, client):
        seed(peer, tmp_path)
        reference(peer, event(2, "!撤回", reply=50))
        primary = receive(peer, "delete_msg")
        assert primary["params"] == {"message_id": 50}
        respond(peer, primary)
        trigger = receive(peer, "delete_msg")
        assert trigger["params"] == {"message_id": 2}
        respond(peer, trigger)
        wait(tmp_path, 2)
        quiet(peer)
        history = client.get("/api/messages/history").json()
        assert [entry["seq"] for entry in history] == [1, 2, 3]
        assert history[1]["external_id"] == "50"
        assert history[1]["text"] == "retained bot message"
        assert not history[0]["recalled"]
        assert history[1]["recalled"] and history[2]["recalled"]
        assert "Also delete the caller" in str(client.get("/api/config").json())


@pytest.mark.parametrize(
    "scenario",
    [
        (300, 200, "member", False),
        (300, 200, "admin", True),
        (300, 200, "owner", True),
        (300, 900, "member", True),
        (None, 200, "member", False),
        (None, 900, "member", False),
    ],
)
def test_native_admin_policy_uses_platform_permissions(
    tmp_path, native_server, scenario
) -> None:
    group, user, role, allowed = scenario
    with connected(tmp_path, native_server, permission="admin") as (peer, _):
        seed(peer, tmp_path, group=group, user=user)
        reference(
            peer,
            event(2, "ReVoKe", group=group, user=user, role=role, reply=50),
            kind="group" if group is not None else "private",
        )
        if group is not None and user != 900:
            lookup = receive(peer, "get_group_member_info")
            respond(
                peer,
                lookup,
                {
                    "group_id": group,
                    "user_id": user,
                    "nickname": "caller",
                    "card": "",
                    "role": role,
                    "sex": "unknown",
                },
            )
        if allowed:
            deletion = receive(peer, "delete_msg")
            assert deletion["params"]["message_id"] == 50
            respond(peer, deletion)
        wait(tmp_path, 2)
        quiet(peer)


@pytest.mark.parametrize(
    "scenario",
    [
        (200, 300, "group", 50, None),
        (100, 301, "group", 50, {"group_id": 300}),
        (100, 300, "private", 50, None),
        (100, 300, "group", 50, {"group_id": None}),
        (100, 300, "group", 999, {"message_id": 50}),
        (100, 300, "group", 50, {"group_id": 301}),
    ],
)
def test_native_unverified_reference_never_deletes(
    tmp_path, native_server, scenario
) -> None:
    author, group, kind, identity, extra = scenario
    with connected(tmp_path, native_server, feedback="silent") as (peer, _):
        seed(peer, tmp_path)
        reference(
            peer,
            event(2, "撤回", group=group, reply=identity),
            author=author,
            kind=kind,
            extra=extra,
        )
        wait(tmp_path, 2)
        quiet(peer)


def test_unknown_primary_stops_trigger_and_reaction_without_retry(
    tmp_path, native_server
) -> None:
    with connected(
        tmp_path, native_server, remove_trigger=True, feedback="reaction"
    ) as (peer, _):
        seed(peer, tmp_path)
        reference(peer, event(2, "撤回", reply=50))
        receive(
            peer, "delete_msg"
        )  # Lose the response; the native API timeout expires.
        wait(tmp_path, 2)
        quiet(peer)


@pytest.mark.parametrize("failed", [False, True])
def test_reaction_reflects_confirmed_delete_result(
    tmp_path, native_server, failed
) -> None:
    with connected(
        tmp_path, native_server, remove_trigger=failed, feedback="reaction"
    ) as (peer, _):
        seed(peer, tmp_path)
        reference(peer, event(2, "撤回", reply=50))
        deletion = receive(peer, "delete_msg")
        respond(peer, deletion, failed=failed)
        reaction = receive(peer, "set_msg_emoji_like")
        assert reaction["params"] == {
            "message_id": 2,
            "emoji_id": "424" if failed else "124",
        }
        respond(
            peer, reaction, failed=True
        )  # Unsupported extension does not replay delete.
        wait(tmp_path, 2)
        quiet(peer)


def test_default_feedback_reacts_after_confirmed_delete(
    tmp_path, native_server
) -> None:
    """Use platform reactions by default without changing explicit silent policy."""
    with connected(tmp_path, native_server, use_default_feedback=True) as (peer, _):
        seed(peer, tmp_path)
        reference(peer, event(2, "撤回", reply=50))
        deletion = receive(peer, "delete_msg")
        respond(peer, deletion)
        reaction = receive(peer, "set_msg_emoji_like")
        assert reaction["params"] == {"message_id": 2, "emoji_id": "124"}
        respond(peer, reaction)
        wait(tmp_path, 2)
        quiet(peer)


def test_private_reference_cannot_delete_another_users_conversation(
    tmp_path, native_server
) -> None:
    with connected(tmp_path, native_server) as (peer, _):
        seed(peer, tmp_path, group=None, user=200)
        reference(
            peer, event(2, "撤回", group=None, user=201, reply=50), kind="private"
        )
        wait(tmp_path, 2)
        quiet(peer)


def test_other_bot_cannot_delete_another_authors_message(
    tmp_path, native_server
) -> None:
    with connected(tmp_path, native_server) as (peer, client):
        seed(peer, tmp_path)
        with connect(
            str(client.base_url).replace("http", "ws").rstrip("/") + "/onebot/v11/ws",
            additional_headers={"X-Self-ID": "101"},
            open_timeout=5,
        ) as other:
            request = event(2, "撤回", reply=50)
            request["self_id"] = 101
            reference(other, request, author=100)
            wait(tmp_path, 2)
            quiet(other)
            quiet(peer)


def test_native_revoke_exact_grammar_and_configured_prefixes(
    tmp_path, native_server
) -> None:
    with connected(tmp_path, native_server) as (peer, _):
        seed(peer, tmp_path)
        for identity, text in enumerate(
            ("revoke 50", "!撤回 50", "!revoke --help", "revoke-all"), start=2
        ):
            reference(peer, event(identity, text, reply=50))
            wait(tmp_path, identity)
            quiet(peer)
        reference(peer, event(10, "! ReVoKe", reply=50))
        deletion = receive(peer, "delete_msg")
        assert deletion["params"]["message_id"] == 50
        respond(peer, deletion)
        wait(tmp_path, 10)
        quiet(peer)


def test_unrecorded_group_message_can_be_verified_by_platform(
    tmp_path, native_server
) -> None:
    """Require no prior emission when the native lookup proves the current group."""
    with connected(tmp_path, native_server) as (peer, _):
        reference(peer, event(2, "撤回", reply=999))
        deletion = receive(peer, "delete_msg")
        assert deletion["params"] == {"message_id": 999}
        respond(peer, deletion)
        wait(tmp_path, 2)
        quiet(peer)
