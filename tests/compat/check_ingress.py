"""Verify real optional Adapter models against the shared Messaging boundary."""

from collections.abc import AsyncIterator
from typing import Any, Never

import nonebot
import pytest

from apeiria.db import Database, initialize
from apeiria.messaging import Message
from apeiria.messaging.messages import Messages
from apeiria.messaging.native.ingress import incoming

nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets")
nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_uninfo")


@pytest.fixture
async def messages(tmp_path) -> AsyncIterator[Messages]:
    """Own an isolated real message store through each contract check."""
    path = tmp_path / "messages.sqlite"
    initialize(path)
    database = Database(path)
    try:
        yield Messages(database.gate)
    finally:
        await database.close()


def offline(adapter) -> Any:
    """Reject every platform API; basic extraction must need no network effects."""

    async def refuse(*_args: Any, **_kwargs: Any) -> Never:
        """Expose unnecessary platform lookups rather than returning fake metadata."""
        reason = "Basic message capture attempted a platform API"
        raise AssertionError(reason)

    adapter._call_api = refuse
    adapter.driver.request = refuse
    return adapter


async def test_onebot_v11_keeps_card_nickname_and_native_role_separate(
    messages,
) -> None:
    """Read role and nickname from the current event without a member lookup."""
    from nonebot.adapters.onebot.v11 import (
        Adapter,
        Bot,
        GroupMessageEvent,
        PrivateMessageEvent,
    )

    from apeiria.messaging.adapters.platforms.onebot11.boundary import details

    bot = Bot(offline(Adapter(nonebot.get_driver())), "100")
    event = GroupMessageEvent(
        time=1,
        self_id=100,
        post_type="message",
        sub_type="normal",
        message_type="group",
        group_id=300,
        user_id=200,
        message_id=1,
        message="hello",
        raw_message="hello",
        font=0,
        sender={
            "user_id": 200,
            "nickname": "Global name",
            "card": "Group card",
            "role": "admin",
            "title": "Verified organizer",
        },
    )

    value = details(bot, event)

    assert value is not None
    assert value.sender_name == "Group card"
    assert value.sender_nickname == "Global name"
    assert value.platform_role == "admin"

    captured = await incoming(bot, event)
    assert captured is not None
    saved = await messages.record(captured)
    assert saved.message.sender_name == "Group card"
    assert saved.message.sender_nickname == "Global name"
    assert saved.message.platform_role == "admin"
    assert saved.message.sender_title == "Verified organizer"

    private = PrivateMessageEvent(
        time=1,
        self_id=100,
        post_type="message",
        sub_type="friend",
        message_type="private",
        user_id=200,
        message_id=2,
        message="hello",
        raw_message="hello",
        font=0,
        sender={"user_id": 200, "nickname": "Global name"},
    )
    private_details = details(bot, private)
    assert private_details is not None and private_details.platform_role is None


async def record_case(
    messages, bot, event, *, kind, target, parent="", external_id="42"
) -> Message:
    """Verify detached facts, raw observation, replay identity and durable ordering."""
    value = await incoming(bot, event)
    assert value is not None
    assert (value.channel.kind, value.channel.target, value.channel.parent) == (
        kind,
        target,
        parent,
    )
    assert value.external_id == external_id
    assert value.text == "hello"
    assert value.direction == "in" and value.origin.kind == "unknown"
    first = await messages.record(value)
    repeated = await messages.record(await incoming(bot, event.model_copy(deep=True)))
    assert first.created and not repeated.created
    assert first.message.recipient is not None
    assert first.message.recipient.kind == ("bot" if kind == "private" else kind)
    assert first.message.id == repeated.message.id
    assert len(await messages.history()) == 1
    observed = await messages.observations(first.message.id)
    assert len(observed) == 1 and observed[0].omitted is None
    assert observed[0].payload is not None
    return first.message


@pytest.mark.parametrize("private", [True, False])
async def test_discord_preserves_native_channel_and_guild_scope_without_metadata_calls(
    messages, private
) -> None:
    """Keep Discord DM and guild channel identities without metadata queries."""
    from nonebot.adapters.discord import Adapter, Bot
    from nonebot.adapters.discord.config import BotInfo
    from nonebot.adapters.discord.event import (
        DirectMessageCreateEvent,
        GuildMessageCreateEvent,
    )

    bot = Bot(offline(Adapter(nonebot.get_driver())), "100", BotInfo(token="fixture"))
    event_class = DirectMessageCreateEvent if private else GuildMessageCreateEvent
    event = event_class.model_validate(
        {
            "id": "42",
            "channel_id": "300",
            "author": {
                "id": "200",
                "username": "Alice",
                "global_name": "Global Alice",
                "discriminator": "0",
                "avatar": None,
                "bot": True,
            },
            "content": "hello",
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
            **({} if private else {"guild_id": "400"}),
            **(
                {}
                if private
                else {
                    "member": {
                        "nick": "Group Card",
                        "roles": ["10", "20"],
                        "joined_at": "2026-01-01T00:00:00+00:00",
                        "flags": 0,
                        "permissions": "8",
                    }
                }
            ),
        }
    )
    from apeiria.messaging.adapters.platforms.discord.boundary import details

    identity = details(bot, event)
    assert identity is not None
    assert identity.sender_nickname == "Global Alice"
    assert identity.sender_name == ("Global Alice" if private else "Group Card")
    assert identity.platform_role == (
        None if private else "role_ids=10,20; permissions=8"
    )
    assert identity.sender_bot_confirmed
    saved = await record_case(
        messages,
        bot,
        event,
        kind="private" if private else "channel",
        target="300",
        parent="" if private else "400",
    )
    assert saved.sender_name == ("Global Alice" if private else "Group Card")
    assert saved.sender_nickname == "Global Alice"
    assert saved.platform_role == (None if private else "role_ids=10,20; permissions=8")
    assert saved.sender_bot_confirmed


async def test_satori_preserves_member_identity_roles_and_confirmed_bot(
    messages,
) -> None:
    """Retain Satori member aliases, native role names and official Bot status."""
    from nonebot.adapters.satori import Adapter, Bot
    from nonebot.adapters.satori.config import ClientInfo
    from nonebot.adapters.satori.event import MessageCreatedEvent
    from nonebot.adapters.satori.models import Login

    bot = Bot(
        offline(Adapter(nonebot.get_driver())),
        "100",
        Login(platform="fixture", user={"id": "100"}),
        ClientInfo(port=1),
        [],
    )
    event = MessageCreatedEvent.model_validate(
        {
            "type": "message-created",
            "timestamp": 1790812800000,
            "login": {"platform": "fixture", "user": {"id": "100"}},
            "channel": {"id": "room", "type": 0, "parent_id": "guild"},
            "guild": {"id": "guild"},
            "user": {
                "id": "200",
                "name": "Global name",
                "nick": "Display nickname",
                "is_bot": True,
            },
            "member": {
                "user": {"id": "200"},
                "nick": "Group card",
                "roles": [{"id": "moderator", "name": "Moderator"}],
            },
            "message": {"id": "42", "content": "hello"},
        }
    )

    from apeiria.messaging.adapters.platforms.satori.boundary import details

    identity = details(bot, event)
    assert identity is not None
    assert identity.sender_name == "Group card"
    assert identity.sender_nickname == "Global name"
    assert identity.platform_role == "roles=Moderator"
    assert identity.sender_bot_confirmed
    captured = await incoming(bot, event)
    assert captured is not None
    saved = await messages.record(captured)
    assert saved.message.sender_name == "Group card"
    assert saved.message.sender_nickname == "Global name"
    assert saved.message.platform_role == "roles=Moderator"
    assert saved.message.sender_bot_confirmed


@pytest.mark.parametrize(
    ("private", "sender_type"),
    [(True, "user"), (False, "user"), (False, "app")],
)
async def test_feishu_native_event_keeps_open_id_and_sender_class(
    messages, private, sender_type
) -> None:
    """Preserve Feishu OpenID and official app sender classification."""
    from nonebot.adapters.feishu import Adapter, Bot
    from nonebot.adapters.feishu.config import BotConfig
    from nonebot.adapters.feishu.event import GroupMessageEvent, PrivateMessageEvent
    from nonebot.adapters.feishu.models import BotInfo

    bot = Bot(
        offline(Adapter(nonebot.get_driver())),
        "bot",
        bot_config=BotConfig(
            app_id="app", app_secret="fixture", verification_token="fixture"
        ),
        bot_info=BotInfo(
            activate_status=1,
            app_name="Bot",
            avatar_url="https://example.com/avatar",
            ip_white_list=[],
            open_id="bot",
        ),
    )
    event_class = PrivateMessageEvent if private else GroupMessageEvent
    event = event_class.model_validate(
        {
            "header": {
                "event_id": "event-42",
                "event_type": "im.message.receive_v1",
                "create_time": "1000000",
                "token": "fixture",
                "app_id": "app",
                "tenant_key": "tenant",
            },
            "event": {
                "sender": {
                    "sender_id": {
                        "union_id": "union",
                        "user_id": "user",
                        "open_id": "alice",
                    },
                    "sender_type": sender_type,
                    "tenant_key": "tenant",
                },
                "message": {
                    "message_id": "42",
                    "create_time": "1000000",
                    "chat_id": "room",
                    "chat_type": "p2p" if private else "group",
                    "message_type": "text",
                    "content": '{"text":"hello"}',
                },
            },
        }
    )
    saved = await record_case(
        messages,
        bot,
        event,
        kind="private" if private else "group",
        target="alice" if private else "room",
    )
    assert saved.sender_bot_confirmed is (sender_type == "app")


@pytest.mark.parametrize("private", [True, False])
async def test_qq_official_native_identities_do_not_need_role_queries(
    messages, private
) -> None:
    """Prefer current QQ OpenID facts without querying member roles."""
    from nonebot.adapters.qq import Adapter, Bot
    from nonebot.adapters.qq.config import BotInfo
    from nonebot.adapters.qq.event import (
        C2CMessageCreateEvent,
        GroupAtMessageCreateEvent,
    )

    bot = Bot(
        offline(Adapter(nonebot.get_driver())),
        "100",
        BotInfo(id="100", secret="fixture"),
    )
    event_class = C2CMessageCreateEvent if private else GroupAtMessageCreateEvent
    event = event_class.model_validate(
        {
            "id": "42",
            "content": "hello",
            "timestamp": "2026-10-01T00:00:00+00:00",
            "author": {
                "id": "legacy",
                "user_openid": "alice",
                "username": "Alice",
            }
            if private
            else {
                "id": "alice",
                "member_openid": "alice",
                "bot": True,
                "member_role": "owner",
                "username": "Alice",
            },
            **({} if private else {"group_id": "group", "group_openid": "room"}),
        }
    )
    saved = await record_case(
        messages,
        bot,
        event,
        kind="private" if private else "group",
        target="alice" if private else "room",
    )
    assert saved.sender_name == "Alice"
    assert saved.platform_role == (None if private else "owner")
    assert saved.sender_bot_confirmed is not private


async def test_qq_group_message_event_keeps_uninfo_profile(messages) -> None:
    """Capture name, avatar and role from a plain QQ group message event."""
    from nonebot.adapters.qq import Adapter, Bot
    from nonebot.adapters.qq.config import BotInfo
    from nonebot.adapters.qq.event import GroupMessageCreateEvent

    bot = Bot(
        offline(Adapter(nonebot.get_driver())),
        "100",
        BotInfo(id="100", secret="fixture"),
    )
    event = GroupMessageCreateEvent.model_validate(
        {
            "id": "42",
            "content": "hello",
            "timestamp": "2026-10-01T00:00:00+00:00",
            "author": {
                "id": "alice",
                "member_openid": "alice",
                "bot": False,
                "member_role": "owner",
                "username": "Alice",
            },
            "group_id": "group",
            "group_openid": "room",
        }
    )
    saved = await record_case(messages, bot, event, kind="group", target="room")
    assert saved.sender_name == "Alice"
    assert saved.sender_avatar == "https://q.qlogo.cn/qqapp/100/alice/640"
    assert saved.platform_role == "owner"


@pytest.mark.parametrize("private", [True, False])
async def test_milky_preserves_source_sequence_and_scene_without_member_fetch(
    messages, private
) -> None:
    """Scope Milky sequences by real peer and scene without member queries."""
    from nonebot.adapters.milky import Adapter, Bot
    from nonebot.adapters.milky.config import ClientInfo
    from nonebot.adapters.milky.event import MessageEvent

    bot = Bot(offline(Adapter(nonebot.get_driver())), "100", ClientInfo())
    scene = "friend" if private else "group"
    target = 200 if private else 300
    event = MessageEvent.model_validate(
        {
            "time": 1000,
            "self_id": 100,
            "data": {
                "message_scene": scene,
                "peer_id": target,
                "message_seq": 42,
                "sender_id": 200,
                "time": 1000,
                **(
                    {}
                    if private
                    else {
                        "group_member": {
                            "user_id": 200,
                            "nickname": "Global Alice",
                            "sex": "unknown",
                            "group_id": 300,
                            "card": "Group Alice",
                            "title": "Volunteer",
                            "level": 5,
                            "role": "admin",
                            "join_time": 100,
                            "last_sent_time": 999,
                        }
                    }
                ),
                "segments": [{"type": "text", "data": {"text": "hello"}}],
            },
        }
    ).convert()
    saved = await record_case(
        messages,
        bot,
        event,
        kind="private" if private else "group",
        target=str(target),
        external_id=f"42@{scene}:{target}",
    )
    assert saved.sender_name == (None if private else "Group Alice")
    assert saved.sender_nickname == (None if private else "Global Alice")
    assert saved.platform_role == (None if private else "admin")
    assert saved.sender_title == (None if private else "Volunteer")
