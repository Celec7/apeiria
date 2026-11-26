"""Exercise native API callbacks for additional confirmed-send protocols."""

from typing import Any

import nonebot
import pytest

from apeiria.messaging import Origin
from apeiria.messaging.origin import origin

nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets")
nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_uninfo")


@pytest.mark.parametrize("scene", ["private", "group", "channel"])
async def test_onebot12_confirmed_native_send_uses_same_address_as_ingress(
    messages, scene
) -> None:
    """Use explicit OneBot V12 destinations through native send callbacks."""
    from nonebot.adapters.onebot.v12 import Adapter, Bot, Message

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", "fixture", "qq")
    calls = []

    async def transport(_bot, api, **data: Any) -> dict[str, Any]:
        """Return a platform-confirmed ID without replacing the native API hook."""
        calls.append((api, data))
        return {"message_id": "42", "time": 1000}

    adapter._call_api = transport
    fields = {
        "user_id": "alice" if scene == "private" else "100",
        **({"group_id": "room"} if scene == "group" else {}),
        **({"channel_id": "room", "guild_id": "guild"} if scene == "channel" else {}),
    }
    with origin(Origin(kind="plugin", plugin="fixture.sender")):
        await bot.send_message(detail_type=scene, message=Message("hello"), **fields)
    rows = await messages.history()
    assert len(rows) == 1
    row = rows[0]
    assert row.channel.platform == "onebot.v12.qq"
    assert row.channel.kind == scene
    assert row.recipient.kind == ("user" if scene == "private" else scene)
    assert row.channel.target == ("alice" if scene == "private" else "room")
    assert row.channel.parent == ("guild" if scene == "channel" else "")
    assert row.direction == "out" and row.sender == "100"
    assert row.text == "hello" and row.external_id == "42"
    assert row.origin == Origin(kind="plugin", plugin="fixture.sender")
    assert len(calls) == 1
    await bot.get_message(message_id="42")
    assert len(await messages.history()) == 1
    observed = await messages.observations(row.id)
    assert len(observed) == 1 and observed[0].kind == "api"
    assert observed[0].payload["request"]["detail_type"] == scene


@pytest.mark.parametrize("private", [True, False])
async def test_milky_uses_native_sequence_scope_without_additional_platform_calls(
    messages, private
) -> None:
    """Keep Milky confirmation sequences compatible with incoming identities."""
    from nonebot.adapters.milky import Adapter, Bot, Message
    from nonebot.adapters.milky.config import ClientInfo
    from nonebot.adapters.milky.model.api import MessageResponse

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", ClientInfo())
    calls = []

    async def transport(_bot, api, **data: Any) -> MessageResponse:
        """Return the actual typed Adapter result through NoneBot's native hook."""
        calls.append((api, data))
        return MessageResponse(message_seq=42, time=1000)

    adapter._call_api = transport
    if private:
        await bot.send_private_message(user_id=200, message=Message("hello"))
    else:
        await bot.send_group_message(group_id=300, message=Message("hello"))
    rows = await messages.history()
    assert len(rows) == 1
    row = rows[0]
    assert row.channel.platform == "milky"
    assert row.channel.kind == ("private" if private else "group")
    assert row.channel.target == ("200" if private else "300")
    assert row.external_id == ("42@friend:200" if private else "42@group:300")
    assert row.text == "hello" and row.sent_at_ms == 1000000
    assert row.sender == "100" and row.direction == "out"
    assert len(calls) == 1


@pytest.mark.parametrize("private", [True, False])
async def test_qq_native_confirmation_does_not_mistake_uploads_for_message_sends(
    messages, private
) -> None:
    """Record QQ message confirmations while ignoring file upload results."""
    from nonebot.adapters.qq import Adapter, Bot
    from nonebot.adapters.qq.config import BotInfo
    from nonebot.adapters.qq.models import (
        PostC2CMessagesReturn,
        PostGroupMessagesReturn,
    )

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", BotInfo(id="100", secret="fixture"))
    calls = []
    response = PostC2CMessagesReturn if private else PostGroupMessagesReturn

    async def transport(_bot, api, **data: Any) -> Any:
        """Expose only genuine message-result IDs; an upload ID is not a send."""
        calls.append((api, data))
        return response(id="42", timestamp="2026-10-01T00:00:00+00:00")

    adapter._call_api = transport
    if private:
        await bot.post_c2c_messages(openid="alice", msg_type=0, content="hello")
        await bot.post_c2c_files(
            openid="alice", file_type=1, url="https://example.org/a"
        )
    else:
        await bot.post_group_messages(group_openid="room", msg_type=0, content="hello")
        await bot.post_group_files(
            group_openid="room", file_type=1, url="https://example.org/a"
        )
    rows = await messages.history()
    assert len(rows) == 1
    row = rows[0]
    assert row.channel.platform == "qq"
    assert row.channel.kind == ("private" if private else "group")
    assert row.channel.target == ("alice" if private else "room")
    assert row.external_id == "42" and row.text == "hello"
    assert row.sender == "100" and row.direction == "out"
    assert len(calls) == 2


async def test_onebot12_echo_enriches_confirmed_send_without_consuming_sequence(
    messages,
) -> None:
    """Attach a native echo observation to the existing confirmed message."""
    from nonebot.adapters.onebot.v12 import Adapter, Bot, Message

    from apeiria.messaging.native.ingress import incoming

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", "fixture", "qq")

    async def transport(_bot, _api, **_data: Any) -> dict[str, Any]:
        """Return the same genuine platform identity later observed by an echo."""
        return {"message_id": "42", "time": 1000}

    adapter._call_api = transport
    await bot.send_message(
        detail_type="group", group_id="room", message=Message("hello")
    )
    event = adapter.json_to_event(
        {
            "id": "event",
            "time": 1000,
            "type": "message",
            "detail_type": "group",
            "sub_type": "",
            "self": {"platform": "qq", "user_id": "100"},
            "message_id": "42",
            "message": [{"type": "text", "data": {"text": "hello"}}],
            "alt_message": "hello",
            "user_id": "100",
            "group_id": "room",
        }
    )
    value = await incoming(bot, event)
    assert value is not None
    recorded = await messages.record(value)
    assert not recorded.created and recorded.message.seq == 1
    assert len(await messages.history()) == 1
    assert {row.kind for row in await messages.observations(recorded.message.id)} == {
        "api",
        "event",
    }


@pytest.mark.parametrize("identity", [None, "", True, False, {}, []])
async def test_onebot12_absent_or_invalid_confirmation_never_creates_sent_fact(
    messages, identity
) -> None:
    """Preserve native returns without inventing sent facts from invalid IDs."""
    from nonebot.adapters.onebot.v12 import Adapter, Bot, Message

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", "fixture", "qq")

    async def transport(_bot, _api, **_data: Any) -> dict[str, Any]:
        """Return a successful API envelope that does not confirm a message identity."""
        return {"message_id": identity}

    adapter._call_api = transport
    response = await bot.send_message(
        detail_type="private", user_id="alice", message=Message("hello")
    )
    assert response == {"message_id": identity}
    assert not await messages.history()


async def test_native_api_failure_is_preserved_without_record_or_retry(
    messages,
) -> None:
    """Leave failed sends unchanged without creating history or retrying."""
    from nonebot.adapters.onebot.v12 import Adapter, Bot, Message

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", "fixture", "qq")
    calls = []

    async def transport(_bot, api, **_data: Any) -> Any:
        """Surface the original transport failure through NoneBot's API caller."""
        calls.append(api)
        reason = "fixture transport failed"
        raise RuntimeError(reason)

    adapter._call_api = transport
    with pytest.raises(RuntimeError, match="fixture transport failed"):
        await bot.send_message(
            detail_type="private", user_id="alice", message=Message("hello")
        )
    assert calls == ["send_message"]
    assert not await messages.history()


def discord_payload() -> dict[str, Any]:
    """Return a complete native message confirmation with an explicit reply ID."""
    return {
        "id": "42",
        "channel_id": "300",
        "author": {
            "id": "100",
            "username": "Bot",
            "discriminator": "0",
            "avatar": None,
        },
        "content": "confirmed hello",
        "timestamp": "2026-10-01T00:00:00+00:00",
        "edited_timestamp": None,
        "tts": False,
        "mention_everyone": False,
        "mentions": [],
        "mention_roles": [],
        "attachments": [],
        "embeds": [],
        "pinned": False,
        "type": 0,
        "message_reference": {"message_id": "41", "channel_id": "300"},
    }


@pytest.mark.parametrize("kind", [1, 3, 0, 11])
async def test_discord_confirmed_messages_use_actual_content_and_current_channel(
    messages, kind
) -> None:
    """Record DM, group DM, guild and thread destinations from native confirmations."""
    from nonebot.adapters.discord import Adapter, Bot
    from nonebot.adapters.discord.api import Channel, MessageGet
    from nonebot.adapters.discord.config import BotInfo

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", BotInfo(token="fixture"))
    calls = []
    confirmed = MessageGet.model_validate(discord_payload())

    async def transport(_bot, api, **data: Any) -> Any:
        """Supply real SDK response models without substituting observation logic."""
        calls.append((api, data))
        if api == "get_channel":
            return Channel.model_validate(
                {
                    "id": "300",
                    "type": kind,
                    **({} if kind in {1, 3} else {"guild_id": "400"}),
                }
            )
        assert api in {"create_message", "get_channel_message"}
        return confirmed

    adapter._call_api = transport
    with origin(Origin(kind="plugin", plugin="fixture.discord")):
        result = await bot.create_message(channel_id="300", content="requested hello")
    assert result is confirmed
    (row,) = await messages.history()
    assert (row.channel.platform, row.channel.kind, row.channel.target) == (
        "discord",
        "private" if kind in {1, 3} else "channel",
        "300",
    )
    assert row.channel.parent == ("" if kind in {1, 3} else "400")
    assert row.text == "confirmed hello" and row.external_id == "42"
    assert row.reply_to == "41" and row.sent_at_ms == 1790812800000
    assert row.recipient.id == "300" and row.recipient.kind == "channel"
    assert row.origin == Origin(kind="plugin", plugin="fixture.discord")
    assert row.sender == "100" and row.direction == "out"
    assert [api for api, _ in calls] == ["create_message", "get_channel"]
    await bot.get_channel_message(channel_id="300", message_id="42")
    assert len(await messages.history()) == 1
    observed = await messages.observations(row.id)
    assert observed[0].omitted is None
    assert observed[0].payload["result"]["content"] == "confirmed hello"


@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize("context", ["match", "foreign_bot", "other_channel"])
async def test_discord_context_is_scoped_and_native_echo_keeps_one_sequence(
    messages, private, context
) -> None:
    """Use only matching context and merge native echo with its API confirmation."""
    from nonebot.adapters.discord import Adapter, Bot
    from nonebot.adapters.discord.api import Channel, MessageGet
    from nonebot.adapters.discord.config import BotInfo
    from nonebot.adapters.discord.event import (
        DirectMessageCreateEvent,
        GuildMessageCreateEvent,
    )
    from nonebot.matcher import current_bot, current_event

    from apeiria.messaging.native.ingress import incoming

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", BotInfo(token="fixture"))
    calls = []
    payload = discord_payload()
    payload["attachments"] = [
        {
            "id": "500",
            "filename": "file.txt",
            "size": 4,
            "url": "https://example.org/file.txt",
            "proxy_url": "https://example.org/proxy.txt",
        }
    ]
    confirmed = MessageGet.model_validate(payload)
    event_type = DirectMessageCreateEvent if private else GuildMessageCreateEvent
    active = event_type.model_validate(
        {
            **discord_payload(),
            "id": "41",
            "channel_id": "350" if context == "other_channel" else "300",
            **({} if private else {"guild_id": "400"}),
        }
    )

    async def transport(_bot, api, **_data: Any) -> Any:
        """Expose only the current route lookup when Matcher context is unrelated."""
        calls.append(api)
        if api == "get_channel":
            return Channel.model_validate(
                {
                    "id": "300",
                    "type": 1 if private else 0,
                    **({} if private else {"guild_id": "500"}),
                }
            )
        assert api == "create_message"
        return confirmed

    adapter._call_api = transport
    selected = (
        Bot(adapter, "999", BotInfo(token="other")) if context == "foreign_bot" else bot
    )
    bot_token = current_bot.set(selected)
    event_token = current_event.set(active)
    try:
        with origin(Origin(kind="plugin", plugin="fixture.discord")):
            assert (
                await bot.create_message(channel_id=300, content="hello") is confirmed
            )
    finally:
        current_event.reset(event_token)
        current_bot.reset(bot_token)
    parent = "400" if context == "match" else "500"
    echo = event_type.model_validate(
        {**payload, **({} if private else {"guild_id": parent})}
    )
    value = await incoming(bot, echo)
    assert value is not None
    recorded = await messages.record(value)
    assert not recorded.created and recorded.message.seq == 1
    assert recorded.message.channel.parent == ("" if private else parent)
    assert recorded.message.recipient.kind == "channel"
    assert recorded.message.origin.plugin == "fixture.discord"
    assert recorded.message.reply_to == "41"
    assert any(part.type == "attachment" for part in recorded.message.segments)
    assert len(await messages.history()) == 1
    assert {row.kind for row in await messages.observations(recorded.message.id)} == {
        "api",
        "event",
    }
    assert calls == (
        ["create_message"] if context == "match" else ["create_message", "get_channel"]
    )


@pytest.mark.parametrize(
    "failure",
    [
        "timeout",
        "error",
        "lookup_mismatch",
        "missing_guild",
        "response_channel",
        "response_author",
        "no_confirmation",
    ],
)
async def test_discord_unconfirmed_scope_preserves_send_result_without_retry(
    messages, monkeypatch, failure
) -> None:
    """Preserve native effects when confirmation or destination is unverified."""
    import asyncio

    from nonebot.adapters.discord import Adapter, Bot
    from nonebot.adapters.discord.api import Channel, MessageGet
    from nonebot.adapters.discord.config import BotInfo

    from apeiria.messaging.adapters.platforms.discord import boundary as discord

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100", BotInfo(token="fixture"))
    calls = []
    payload = discord_payload()
    if failure == "response_channel":
        payload["channel_id"] = "350"
    if failure == "response_author":
        payload["author"]["id"] = "999"
    confirmed = (
        None if failure == "no_confirmation" else MessageGet.model_validate(payload)
    )
    monkeypatch.setattr(discord, "LOOKUP_TIMEOUT", 0.01)

    async def transport(_bot, api, **_data: Any) -> Any:
        """Control the lookup independently from a successful native create call."""
        calls.append(api)
        if api == "get_channel":
            if failure == "timeout":
                await asyncio.Event().wait()
            if failure == "error":
                reason = "metadata unavailable"
                raise RuntimeError(reason)
            return Channel.model_validate(
                {
                    "id": "350" if failure == "lookup_mismatch" else "300",
                    "type": 0,
                    **({} if failure == "missing_guild" else {"guild_id": "400"}),
                }
            )
        assert api == "create_message"
        return confirmed

    adapter._call_api = transport
    assert await bot.create_message(channel_id=300, content="hello") is confirmed
    assert not await messages.history()
    assert calls == (
        ["create_message"]
        if failure in {"response_channel", "response_author", "no_confirmation"}
        else ["create_message", "get_channel"]
    )
