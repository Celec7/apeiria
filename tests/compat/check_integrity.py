"""Verify that native message observation preserves caller-owned SDK content."""

import nonebot
import pytest

nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets")
nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_uninfo")


@pytest.mark.parametrize("private", [True, False])
async def test_satori_native_observation_preserves_unknown_element_children(
    messages, private
) -> None:
    """Keep original nested content available to native plugins after capture."""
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
            "message": {
                "id": "42",
                "content": '<custom><at id="201"/>original<img src="https://example.com/image"/></custom>',
            },
        }
    )
    original = str(event.original_message)
    await bot.handle_event(event)
    assert str(event.original_message) == original
    assert str(event.get_message()) == original
    (row,) = await messages.history()
    children = row.segments[0].data["children"]
    assert children[0] == {"type": "at", "data": {"id": "201"}}
    assert children[1]["data"]["text"] == "original"
    from apeiria.messaging import mentions, project

    projected = mentions(row)
    assert projected.state == "partial"
    assert projected.value[0].target == "201" and projected.value[0].path == (0, 0)
    media = project(row).media
    assert media.state == "partial"
    assert media.value[0].url == "https://example.com/image"
    assert media.value[0].path == (0, 2)
    (observed,) = await messages.observations(row.id)
    assert observed.payload["message"]["content"] == event.message.content
