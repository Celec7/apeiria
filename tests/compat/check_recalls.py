"""Exercise native deletion notices through NoneBot's real observer callbacks."""

import nonebot
import pytest

from apeiria.messaging import ChannelKey, NewMessage

nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets")
nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_uninfo")


@pytest.mark.parametrize("private", [True, False])
async def test_onebot11_native_recall_notice_preserves_original_message(
    messages, private
) -> None:
    """Use real SDK event validation and bot dispatch, without platform lookups."""
    from nonebot.adapters.onebot.v11 import Adapter, Bot
    from nonebot.adapters.onebot.v11.event import (
        FriendRecallNoticeEvent,
        GroupRecallNoticeEvent,
    )

    bot = Bot(Adapter(nonebot.get_driver()), "100")
    event_class = FriendRecallNoticeEvent if private else GroupRecallNoticeEvent
    event = event_class.model_validate(
        {
            "post_type": "notice",
            "notice_type": "friend_recall" if private else "group_recall",
            "time": 1000,
            "self_id": 100,
            "user_id": 200,
            "group_id": 300,
            "operator_id": 201,
            "message_id": 41,
        }
    )
    key = ChannelKey(
        platform="onebot.v11",
        bot=bot.self_id,
        kind="private" if private else "group",
        target="200" if private else "300",
    )
    original = (
        await messages.record(
            NewMessage(
                channel=key,
                direction="in",
                sender="200",
                text="original",
                external_id="41",
            )
        )
    ).message
    await bot.handle_event(event)
    await bot.handle_event(event)
    current = await messages.get(original.id)
    assert current.recalled and current.text == "original" and current.seq == 1
    (fact,) = await messages.recalls(original.channel_id)
    assert fact.external_id == "41" and fact.operator == (None if private else "201")
    assert fact.occurred_at_ms == 1000000


@pytest.mark.parametrize("scope", ["private", "group", "channel"])
@pytest.mark.parametrize("operator", ["201", ""])
async def test_onebot12_delete_scopes_include_underlying_platform(
    messages, scope, operator
) -> None:
    """Keep V12 protocol identity and guild scope identical to stored messages."""
    from nonebot.adapters.onebot.v12 import Adapter, Bot
    from nonebot.adapters.onebot.v12.event import (
        ChannelMessageDeleteEvent,
        GroupMessageDeleteEvent,
        PrivateMessageDeleteEvent,
    )

    bot = Bot(Adapter(nonebot.get_driver()), "100", "fixture", "qq")
    cls = {
        "private": PrivateMessageDeleteEvent,
        "group": GroupMessageDeleteEvent,
        "channel": ChannelMessageDeleteEvent,
    }[scope]
    event = cls.model_validate(
        {
            "id": "notice",
            "time": 1000,
            "type": "notice",
            "detail_type": f"{scope}_message_delete",
            "sub_type": "recall",
            "self": {"platform": "qq", "user_id": "100"},
            "user_id": "200",
            "group_id": "300",
            "guild_id": "400",
            "channel_id": "300",
            "operator_id": operator,
            "message_id": "41",
        }
    )
    key = ChannelKey(
        platform="onebot.v12.qq",
        bot=bot.self_id,
        kind=scope,
        target="200" if scope == "private" else "300",
        parent="400" if scope == "channel" else "",
    )
    original = (
        await messages.record(
            NewMessage(
                channel=key,
                direction="in",
                sender="200",
                text="original",
                external_id="41",
            )
        )
    ).message
    await bot.handle_event(event)
    assert (await messages.get(original.id)).recalled
    (fact,) = await messages.recalls(original.channel_id)
    assert fact.external_id == "41"
    expected_operator = None if scope == "private" else operator or None
    assert fact.operator == expected_operator
    foreign = key.model_copy(update={"platform": "onebot.v12.other"})
    assert not (
        await messages.record(
            NewMessage(
                channel=foreign,
                direction="in",
                sender="200",
                text="other",
                external_id="41",
            )
        )
    ).message.recalled


@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize("bulk", [True, False])
async def test_discord_delete_notices_keep_actual_dm_channel_and_guild(
    messages, private, bulk
) -> None:
    """Project native single/bulk targets without assuming a delete operator."""
    from nonebot.adapters.discord import Adapter, Bot
    from nonebot.adapters.discord.config import BotInfo
    from nonebot.adapters.discord.event import (
        DirectMessageDeleteBulkEvent,
        DirectMessageDeleteEvent,
        GuildMessageDeleteBulkEvent,
        GuildMessageDeleteEvent,
    )

    bot = Bot(Adapter(nonebot.get_driver()), "100", BotInfo(token="fixture"))
    cls = (
        (DirectMessageDeleteBulkEvent if private else GuildMessageDeleteBulkEvent)
        if bulk
        else (DirectMessageDeleteEvent if private else GuildMessageDeleteEvent)
    )
    event = cls.model_validate(
        {
            "channel_id": "300",
            **({} if private else {"guild_id": "400"}),
            **({"ids": ["41", "42"]} if bulk else {"id": "41"}),
        }
    )
    key = ChannelKey(
        platform="discord",
        bot=bot.self_id,
        kind="private" if private else "channel",
        target="300",
        parent="" if private else "400",
    )
    rows = [
        (
            await messages.record(
                NewMessage(
                    channel=key,
                    direction="in",
                    sender="200",
                    text="original",
                    external_id=target,
                )
            )
        ).message
        for target in ("41", "42")
    ]
    await bot.handle_event(event)
    assert (await messages.get(rows[0].id)).recalled
    assert (await messages.get(rows[1].id)).recalled == bulk
    for fact in await messages.recalls(rows[0].channel_id):
        assert fact.operator is None and fact.occurred_at_ms is None


@pytest.mark.parametrize("scene", ["friend", "group", "temp"])
async def test_milky_recalls_use_scoped_sequence_and_do_not_guess_temp_sessions(
    messages, scene
) -> None:
    """Record early friend/group evidence and deliberately decline temp ambiguity."""
    from nonebot.adapters.milky import Adapter, Bot
    from nonebot.adapters.milky.config import ClientInfo
    from nonebot.adapters.milky.event import MessageRecallEvent

    bot = Bot(Adapter(nonebot.get_driver()), "100", ClientInfo())
    event = MessageRecallEvent.model_validate(
        {
            "time": 1000,
            "self_id": 100,
            "data": {
                "message_scene": scene,
                "peer_id": 300,
                "message_seq": 41,
                "sender_id": 200,
                "operator_id": 201,
                "display_suffix": "",
            },
        }
    )
    await bot.handle_event(event)
    key = ChannelKey(
        platform="milky",
        bot=bot.self_id,
        kind="private" if scene == "friend" else "group",
        target="300",
    )
    row = (
        await messages.record(
            NewMessage(
                channel=key,
                direction="in",
                sender="200",
                text="original",
                external_id=f"41@{scene}:300",
            )
        )
    ).message
    assert row.recalled == (scene != "temp")
    facts = await messages.recalls(row.channel_id)
    assert len(facts) == (0 if scene == "temp" else 1)
    if facts:
        assert facts[0].operator == "201" and facts[0].occurred_at_ms == 1000000


@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize("moved", [True, False])
async def test_satori_native_delete_uses_physical_channel_identity(
    messages, private, moved
) -> None:
    """Match the original Satori channel and retain underlying platform identity."""
    from nonebot.adapters.satori import Adapter, Bot
    from nonebot.adapters.satori.config import ClientInfo
    from nonebot.adapters.satori.event import MessageDeletedEvent
    from nonebot.adapters.satori.models import Login

    bot = Bot(
        Adapter(nonebot.get_driver()),
        "100",
        Login(platform="discord", user={"id": "100"}),
        ClientInfo(port=1),
        [],
    )
    event = MessageDeletedEvent.model_validate(
        {
            "type": "message-deleted",
            "timestamp": 1000,
            "login": {"platform": "discord", "user": {"id": "100"}},
            "channel": {"id": "300", "type": 1 if private else 0},
            "guild": None if private else {"id": "500" if moved else "400"},
            "user": {"id": "200"},
            "message": {"id": "41", "content": ""},
        }
    )
    key = ChannelKey(
        platform="satori.discord",
        bot=bot.self_id,
        kind="private" if private else "channel",
        target="300",
        parent="" if private else "400",
    )
    row = (
        await messages.record(
            NewMessage(
                channel=key,
                direction="in",
                sender="200",
                text="original",
                external_id="41",
            )
        )
    ).message
    await bot.handle_event(event)
    assert (await messages.get(row.id)).recalled
    (fact,) = await messages.recalls(row.channel_id)
    assert fact.operator is None


@pytest.mark.parametrize(
    "platform", ["onebot.v11", "onebot.v12", "satori", "discord", "milky"]
)
@pytest.mark.parametrize("outcome", ["confirmed", "failed", "unknown"])
async def test_native_delete_api_only_records_confirmed_effects(  # noqa: PLR0915 - protocol scenarios.
    messages, monkeypatch, platform, outcome
) -> None:
    """Observe real Bot.call_api callbacks while containing the remote effect."""
    from typing import Any

    if platform == "onebot.v11":
        from nonebot.adapters.onebot.v11 import Adapter, Bot

        adapter = Adapter(nonebot.get_driver())
        bot = Bot(adapter, "100")
        api, arguments, name = "delete_msg", {"message_id": 41}, platform
    elif platform == "onebot.v12":
        from nonebot.adapters.onebot.v12 import Adapter, Bot

        adapter = Adapter(nonebot.get_driver())
        bot = Bot(adapter, "100", "fixture", "qq")
        api, arguments, name = "delete_message", {"message_id": "41"}, "onebot.v12.qq"
    elif platform == "satori":
        from nonebot.adapters.satori import Adapter, Bot
        from nonebot.adapters.satori.config import ClientInfo
        from nonebot.adapters.satori.models import Login

        adapter = Adapter(nonebot.get_driver())
        bot = Bot(
            adapter,
            "100",
            Login(platform="discord", user={"id": "100"}),
            ClientInfo(port=1),
            [],
        )
        api, arguments, name = (
            "message_delete",
            {"message_id": "41", "channel_id": "300"},
            "satori.discord",
        )
    elif platform == "discord":
        from nonebot.adapters.discord import Adapter, Bot
        from nonebot.adapters.discord.config import BotInfo

        adapter = Adapter(nonebot.get_driver())
        bot = Bot(adapter, "100", BotInfo(token="fixture"))
        api, arguments, name = (
            "delete_message",
            {"message_id": 41, "channel_id": 300},
            platform,
        )
    else:
        from nonebot.adapters.milky import Adapter, Bot
        from nonebot.adapters.milky.config import ClientInfo

        adapter = Adapter(nonebot.get_driver())
        bot = Bot(adapter, "100", ClientInfo())
        api, arguments, name = (
            "recall_group_message",
            {"group_id": 300, "message_seq": 41},
            platform,
        )
    key = ChannelKey(
        platform=name,
        bot=bot.self_id,
        kind="group"
        if platform in {"onebot.v11", "onebot.v12", "milky"}
        else "channel",
        target="300",
        parent="400" if platform in {"discord", "satori"} else "",
    )
    external_id = "41@group:300" if platform == "milky" else "41"
    row = (
        await messages.record(
            NewMessage(
                channel=key,
                direction="out",
                sender="100",
                text="original",
                external_id=external_id,
            )
        )
    ).message
    calls = []

    async def transport(_bot, action, **data: Any):
        """Substitute only the final platform API boundary, preserving native hooks."""
        calls.append((action, data))
        if outcome == "failed":
            reason = "explicit refusal"
            raise ValueError(reason)
        if outcome == "unknown":
            reason = "unknown result"
            raise TimeoutError(reason)

    monkeypatch.setattr(adapter, "_call_api", transport)
    if outcome == "confirmed":
        assert await bot.call_api(api, **arguments) is None
    else:
        with pytest.raises((ValueError, TimeoutError)):
            await bot.call_api(api, **arguments)
    assert len(calls) == 1
    assert (await messages.get(row.id)).recalled == (outcome == "confirmed")
    facts = await messages.recalls(row.channel_id)
    assert len(facts) == (1 if outcome == "confirmed" else 0)
    if facts:
        assert facts[0].kind == "api" and facts[0].operator is None


async def test_id_only_confirmation_does_not_choose_an_arbitrary_local_scope(
    messages, monkeypatch
) -> None:
    """Decline contradictory local scopes even when the ID-only API succeeded."""
    from typing import Any

    from nonebot.adapters.onebot.v11 import Adapter, Bot

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100")
    rows = []
    for target in ("300", "301"):
        key = ChannelKey(platform="onebot.v11", bot="100", kind="group", target=target)
        rows.append(
            (
                await messages.record(
                    NewMessage(
                        channel=key,
                        direction="out",
                        sender="100",
                        text="original",
                        external_id="41",
                    )
                )
            ).message
        )

    calls = []

    async def transport(_bot, _api, **_data: Any):
        """Return the native successful empty result at the external boundary."""
        calls.append(_api)

    monkeypatch.setattr(adapter, "_call_api", transport)
    await bot.call_api("delete_msg", message_id=41)
    assert not any([(await messages.get(row.id)).recalled for row in rows])
    assert await messages.recall_cursor() == 0
    assert len(calls) == 1


async def test_async_delete_acceptance_does_not_become_recall_evidence(
    messages, monkeypatch
) -> None:
    """Keep an asynchronously accepted request separate from completed deletion."""
    from typing import Any

    from nonebot.adapters.onebot.v11 import Adapter, Bot

    adapter = Adapter(nonebot.get_driver())
    bot = Bot(adapter, "100")
    key = ChannelKey(platform="onebot.v11", bot="100", kind="group", target="300")
    row = (
        await messages.record(
            NewMessage(
                channel=key,
                direction="out",
                sender="100",
                text="original",
                external_id="41",
            )
        )
    ).message

    calls = []

    async def transport(_bot, _api, **_data: Any):
        """Return accepted transport completion rather than a deletion observation."""
        calls.append(_api)

    monkeypatch.setattr(adapter, "_call_api", transport)
    await bot.call_api("delete_msg_async", message_id=41)
    assert not (await messages.get(row.id)).recalled
    assert await messages.recall_cursor() == 0
    assert len(calls) == 1


@pytest.mark.parametrize("stored", ["outgoing", "missing", "foreign_author", "group"])
async def test_onebot12_own_private_delete_does_not_treat_sender_as_peer(
    messages, stored
) -> None:
    """Locate own messages by native ID without using the author as a peer."""
    from nonebot.adapters.onebot.v12 import Adapter, Bot
    from nonebot.adapters.onebot.v12.event import PrivateMessageDeleteEvent

    bot = Bot(Adapter(nonebot.get_driver()), "100", "fixture", "qq")
    key = ChannelKey(
        platform="onebot.v12.qq",
        bot="100",
        kind="group" if stored == "group" else "private",
        target="200",
    )
    row = None
    if stored != "missing":
        row = (
            await messages.record(
                NewMessage(
                    channel=key,
                    direction="in" if stored == "foreign_author" else "out",
                    sender="200" if stored == "foreign_author" else "100",
                    text="original",
                    external_id="41",
                )
            )
        ).message
    event = PrivateMessageDeleteEvent.model_validate(
        {
            "id": "notice",
            "time": 1000,
            "type": "notice",
            "detail_type": "private_message_delete",
            "sub_type": "",
            "self": {"platform": "qq", "user_id": "100"},
            "user_id": "100",
            "message_id": "41",
        }
    )
    await bot.handle_event(event)
    channels = await messages.channels()
    assert not any(channel.target == bot.self_id for channel in channels)
    if row is not None:
        assert (await messages.get(row.id)).recalled == (stored == "outgoing")
    else:
        assert await messages.recall_cursor() == 0
