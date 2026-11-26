"""Verify response control addresses against actual optional SDK events."""

import nonebot
import pytest

from apeiria.access import Context, Scope
from apeiria.access.hooks import context
from apeiria.messaging.native.ingress import incoming

nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets")
nonebot.require("nonebot_plugin_alconna")


async def assert_recorded_scope_matches(bot, event) -> None:
    """Keep candidate addresses compatible with the actual native policy context."""
    fact = await incoming(bot, event)
    assert fact is not None
    key = fact.channel
    observed = context(bot, event)
    assert Scope(platform=key.platform, bot=key.bot, user=fact.sender).match(observed)
    assert Scope(
        platform=key.platform,
        bot=key.bot,
        kind=key.kind,
        parent=key.parent,
        channel=key.target,
    ).match(observed)


@pytest.mark.parametrize("private", [True, False])
async def test_satori_access_uses_actual_channel_not_direct_peer(private) -> None:
    """Preserve physical channel and qualified bot identity without profile queries."""
    from nonebot.adapters.satori import Adapter, Bot
    from nonebot.adapters.satori.config import ClientInfo
    from nonebot.adapters.satori.event import MessageCreatedEvent
    from nonebot.adapters.satori.models import Login

    bot = Bot(
        Adapter(nonebot.get_driver()),
        "100",
        Login(platform="discord", user={"id": "100"}),
        ClientInfo(port=1),
        [],
    )
    event = MessageCreatedEvent.model_validate(
        {
            "type": "message-created",
            "timestamp": 1000,
            "login": {"platform": "discord", "user": {"id": "100"}},
            "channel": {"id": "300", "type": 1 if private else 0},
            "guild": None if private else {"id": "400"},
            "user": {"id": "200"},
            "message": {"id": "41", "content": "hello"},
        }
    )
    await assert_recorded_scope_matches(bot, event)
    result = context(bot, event)
    assert result == Context(
        platform="satori.discord",
        bot=bot.self_id,
        user="200",
        kind="private" if private else "channel",
        channel="300",
        parent="" if private else "400",
    )


async def test_onebot12_access_keeps_underlying_platform_and_guild() -> None:
    """Separate channels with the same name in different protocol namespaces."""
    from nonebot.adapters.onebot.v12 import Adapter, Bot
    from nonebot.adapters.onebot.v12.event import ChannelMessageEvent

    bot = Bot(Adapter(nonebot.get_driver()), "100", "fixture", "qq")
    event = ChannelMessageEvent.model_validate(
        {
            "id": "event",
            "time": 1000,
            "type": "message",
            "detail_type": "channel",
            "sub_type": "",
            "self": {"platform": "qq", "user_id": "100"},
            "message_id": "41",
            "message": [{"type": "text", "data": {"text": "hello"}}],
            "alt_message": "hello",
            "user_id": "200",
            "guild_id": "400",
            "channel_id": "300",
        }
    )
    await assert_recorded_scope_matches(bot, event)
    assert context(bot, event) == Context(
        platform="onebot.v12.qq",
        bot="100",
        kind="channel",
        channel="300",
        parent="400",
        user="200",
    )


def test_onebot_notice_preserves_native_peer_target() -> None:
    """Keep the SDK peer routing semantics for non-message matchers."""
    from nonebot.adapters.onebot.v11 import Adapter, Bot
    from nonebot.adapters.onebot.v11.event import FriendAddNoticeEvent

    bot = Bot(Adapter(nonebot.get_driver()), "100")
    event = FriendAddNoticeEvent.model_validate(
        {
            "time": 1000,
            "self_id": 100,
            "post_type": "notice",
            "notice_type": "friend_add",
            "user_id": 200,
        }
    )
    assert context(bot, event) == Context(
        platform="onebot.v11",
        bot="100",
        user="200",
        kind="private",
        channel="200",
        parent="",
    )


def test_native_heartbeat_does_not_invent_subject_or_conversation() -> None:
    """Keep genuinely unavailable event identities unknown."""
    from nonebot.adapters.onebot.v11 import Adapter, Bot
    from nonebot.adapters.onebot.v11.event import HeartbeatMetaEvent

    bot = Bot(Adapter(nonebot.get_driver()), "100")
    event = HeartbeatMetaEvent.model_validate(
        {
            "time": 1000,
            "self_id": 100,
            "post_type": "meta_event",
            "meta_event_type": "heartbeat",
            "status": {"online": True, "good": True},
            "interval": 5000,
        }
    )
    assert context(bot, event) == Context(platform="onebot.v11", bot="100")
