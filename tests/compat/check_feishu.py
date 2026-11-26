"""Verify Feishu and KOOK native send confirmation boundaries."""

from typing import Any

import nonebot
import pytest

from apeiria.messaging import Origin
from apeiria.messaging.origin import origin

nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets")
nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_uninfo")


@pytest.fixture
def feishu_bot() -> Any:
    """Construct the actual SDK Bot with its physical OpenID and application ID."""
    from nonebot.adapters.feishu import Adapter, Bot
    from nonebot.adapters.feishu.config import BotConfig
    from nonebot.adapters.feishu.models import BotInfo

    return Bot(
        Adapter(nonebot.get_driver()),
        "bot",
        bot_config=BotConfig(
            app_id="app", app_secret="fixture", verification_token="fixture"
        ),
        bot_info=BotInfo(
            activate_status=1,
            app_name="Bot",
            avatar_url="https://example.org/avatar",
            ip_white_list=[],
            open_id="bot",
        ),
    )


def feishu_response(*, private: bool) -> dict[str, Any]:
    """Use the documented business envelope and native message response fields."""
    return {
        "code": 0,
        "msg": "success",
        "data": {
            "message_id": "om42",
            "msg_type": "text",
            "create_time": 1790812800000,
            "chat_id": "oc_private" if private else "oc_room",
            "sender": {"id": "app", "id_type": "app_id", "sender_type": "app"},
            "body": {"content": '{"text":"confirmed hello"}'},
            "parent_id": "om41",
        },
    }


@pytest.mark.parametrize("private", [True, False])
async def test_feishu_native_send_checks_business_success_and_resolves_chat_mode(
    messages, feishu_bot, private
) -> None:
    """Keep OpenID peers distinct from chat IDs and private-group visibility."""
    confirmed = feishu_response(private=private)
    calls = []

    async def transport(_bot, api, **data: Any) -> Any:
        """Return real HTTP-JSON shapes without replacing native callback logic."""
        calls.append((api, data))
        if api == "im/v1/chats/oc_room":
            return {"code": 0, "data": {"chat_mode": "group", "chat_type": "private"}}
        assert api == "im/v1/messages"
        return confirmed

    feishu_bot.adapter._call_api = transport
    with origin(Origin(kind="plugin", plugin="fixture.feishu")):
        result = await feishu_bot.send_msg(
            "open_id" if private else "chat_id",
            "ou_peer" if private else "oc_room",
            '{"text":"requested hello"}',
            "text",
        )
    assert result is confirmed
    (row,) = await messages.history()
    assert (row.channel.platform, row.channel.kind, row.channel.target) == (
        "feishu",
        "private" if private else "group",
        "ou_peer" if private else "oc_room",
    )
    assert row.sender == "bot" and row.direction == "out"
    assert row.recipient.kind == ("user" if private else "group")
    assert row.external_id == "om42" and row.reply_to == "om41"
    assert row.text == "confirmed hello" and row.sent_at_ms == 1790812800000
    assert row.origin.plugin == "fixture.feishu"
    assert [api for api, _ in calls] == (
        ["im/v1/messages"] if private else ["im/v1/messages", "im/v1/chats/oc_room"]
    )
    await feishu_bot.get_msgs("chat", "oc_room")
    assert len(await messages.history()) == 1
    observed = await messages.observations(row.id)
    assert observed[0].payload["result"] == confirmed


@pytest.mark.parametrize("code", [1, False, None])
async def test_feishu_business_errors_never_become_sent_facts(
    messages, feishu_bot, code
) -> None:
    """Reject failed or malformed envelopes even if extra data contains an ID."""
    confirmed = {**feishu_response(private=True), "code": code}
    calls = []

    async def transport(_bot, api, **_data: Any) -> Any:
        """Preserve the SDK's raw business-error return without claiming success."""
        calls.append(api)
        return confirmed

    feishu_bot.adapter._call_api = transport
    assert (
        await feishu_bot.send_msg("open_id", "ou_peer", '{"text":"hello"}', "text")
        is confirmed
    )
    assert not await messages.history()
    assert calls == ["im/v1/messages"]


def feishu_event(*, private: bool, chat: str, app: str = "app") -> Any:
    """Parse a native incoming event carrying its chat and OpenID context."""
    from nonebot.adapters.feishu.event import GroupMessageEvent, PrivateMessageEvent

    event_type = PrivateMessageEvent if private else GroupMessageEvent
    return event_type.model_validate(
        {
            "header": {
                "event_id": "ctx",
                "event_type": "im.message.receive_v1",
                "create_time": "1790812800000",
                "token": "fixture",
                "app_id": app,
                "tenant_key": "tenant",
            },
            "event": {
                "sender": {
                    "sender_id": {
                        "union_id": "union",
                        "user_id": "user",
                        "open_id": "ou_peer",
                    },
                    "sender_type": "user",
                    "tenant_key": "tenant",
                },
                "message": {
                    "message_id": "om41",
                    "create_time": "1790812800000",
                    "chat_id": chat,
                    "chat_type": "p2p" if private else "group",
                    "message_type": "text",
                    "content": '{"text":"previous"}',
                },
            },
        }
    )


@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize(
    "context", ["match", "foreign_bot", "foreign_app", "other_chat"]
)
async def test_feishu_uses_only_matching_context_and_never_guesses_private_peers(
    messages, feishu_bot, private, context
) -> None:
    """Reject unrelated Bot, application or chat metadata when normalizing a target."""
    from nonebot.matcher import current_bot, current_event

    response = feishu_response(private=private)
    chat = "oc_private" if private else "oc_room"
    calls = []

    async def transport(_bot, api, **_data: Any) -> Any:
        """Return documented chat_mode independently from chat visibility."""
        calls.append(api)
        if api.startswith("im/v1/chats/"):
            return {
                "code": 0,
                "data": {
                    "chat_mode": "p2p" if private else "group",
                    "chat_type": "private",
                },
            }
        return response

    feishu_bot.adapter._call_api = transport
    event = feishu_event(
        private=private,
        chat="other" if context == "other_chat" else chat,
        app="other_app" if context == "foreign_app" else "app",
    )
    selected = (
        feishu_bot.__class__(
            feishu_bot.adapter,
            "other",
            bot_config=feishu_bot.bot_config,
            bot_info=feishu_bot.bot_info.model_copy(update={"open_id": "other"}),
        )
        if context == "foreign_bot"
        else feishu_bot
    )
    bot_token = current_bot.set(selected)
    event_token = current_event.set(event)
    try:
        assert (
            await feishu_bot.send_msg("chat_id", chat, '{"text":"hello"}', "text")
            is response
        )
    finally:
        current_event.reset(event_token)
        current_bot.reset(bot_token)
    rows = await messages.history()
    if private and context != "match":
        assert not rows
    else:
        (row,) = rows
        assert row.channel.kind == ("private" if private else "group")
        assert row.channel.target == ("ou_peer" if private else "oc_room")
    assert calls == (
        ["im/v1/messages"]
        if context == "match"
        else ["im/v1/messages", f"im/v1/chats/{chat}"]
    )


@pytest.mark.parametrize(
    "failure",
    [
        "timeout",
        "error",
        "business",
        "missing_mode",
        "sender",
        "target",
        "namespace",
        "missing_id",
    ],
)
async def test_feishu_missing_confirmation_or_route_does_not_change_native_result(
    messages, feishu_bot, monkeypatch, failure
) -> None:
    """Preserve native returns without inventing private peers or successful sends."""
    import asyncio

    from apeiria.messaging.adapters.platforms.feishu import boundary as feishu

    response = feishu_response(private=False)
    if failure == "sender":
        response["data"]["sender"]["id"] = "other_app"
    if failure == "target":
        response["data"]["chat_id"] = "other"
    if failure == "missing_id":
        response["data"].pop("message_id")
    calls = []
    monkeypatch.setattr(feishu, "LOOKUP_TIMEOUT", 0.01)

    async def transport(_bot, api, **_data: Any) -> Any:
        """Fail route lookup after the platform has accepted the original send."""
        calls.append(api)
        if api.startswith("im/v1/chats/"):
            if failure == "timeout":
                await asyncio.Event().wait()
            if failure == "error":
                reason = "lookup failed"
                raise RuntimeError(reason)
            return {"code": 1 if failure == "business" else 0, "data": {}}
        return response

    feishu_bot.adapter._call_api = transport
    result = await feishu_bot.call_api(
        "im/v1/messages",
        method="POST",
        params={"receive_id_type": "user_id" if failure == "namespace" else "chat_id"},
        json={
            "receive_id": "oc_room",
            "msg_type": "text",
            "content": '{"text":"hello"}',
        },
    )
    assert result is response
    assert not await messages.history()
    assert calls == (
        ["im/v1/messages"]
        if failure in {"sender", "target", "namespace", "missing_id"}
        else ["im/v1/messages", "im/v1/chats/oc_room"]
    )


@pytest.mark.parametrize("kind", ["text", "image"])
async def test_feishu_native_content_preserves_openid_mentions_and_media_keys(
    messages, feishu_bot, kind
) -> None:
    """Use native SDK segments with real REST mention namespaces and media keys."""
    response = feishu_response(private=True)
    response["data"]["msg_type"] = kind
    if kind == "text":
        response["data"]["body"]["content"] = '{"text":"hi @_user_1"}'
        response["data"]["mentions"] = [
            {
                "key": "@_user_1",
                "id": "ou_mentioned",
                "id_type": "open_id",
                "name": "Alice",
                "tenant_key": "tenant",
            }
        ]
    else:
        response["data"]["body"]["content"] = '{"image_key":"img_key"}'
    calls = []

    async def transport(_bot, api, **_data: Any) -> Any:
        """Return already-created content without exporting or downloading media."""
        calls.append(api)
        return response

    feishu_bot.adapter._call_api = transport
    assert (
        await feishu_bot.send_msg("open_id", "ou_peer", '{"text":"request"}', "text")
        is response
    )
    (row,) = await messages.history()
    if kind == "text":
        assert row.text == "hi "
        assert row.segments[-1].type == "at"
        assert row.segments[-1].data["user_id"] == "ou_mentioned"
    else:
        assert row.segments[0].type == "image"
        assert row.segments[0].data["image_key"] == "img_key"
    assert calls == ["im/v1/messages"]
    observed = await messages.observations(row.id)
    assert observed[0].payload["result"] == response


async def test_cancelled_native_observation_settles_metadata_without_resending(
    messages, feishu_bot
) -> None:
    """Propagate native cancellation and await the in-flight metadata cleanup."""
    import asyncio

    bot = feishu_bot
    create_api = "im/v1/messages"
    lookup_api = "im/v1/chats/oc_room"
    confirmed = feishu_response(private=False)
    entered = asyncio.Event()
    settled = asyncio.Event()
    calls = []

    async def transport(_bot, api, **_data: Any) -> Any:
        """Confirm the send, then block only the read-only route lookup."""
        calls.append(api)
        if api == create_api:
            return confirmed
        assert api == lookup_api
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            settled.set()

    bot.adapter._call_api = transport

    async def send() -> None:
        """Use the actual SDK entry point and native called-api observer."""
        await bot.send_msg("chat_id", "oc_room", '{"text":"hello"}', "text")

    task = asyncio.create_task(send())
    try:
        async with asyncio.timeout(5):
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert settled.is_set()
        assert calls == [create_api, lookup_api]
        assert not await messages.history()
        assert not await messages.channels()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
