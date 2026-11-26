"""Verify persisted trait schemas against genuine optional SDK message segments."""

import nonebot
import pytest

from apeiria.messaging import ChannelKey, NewMessage, mentions
from apeiria.messaging.native.capture import parts

nonebot.init(_env_file=(), driver="~fastapi+~httpx+~websockets")
nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_uninfo")


@pytest.mark.parametrize(
    ("platform", "target", "kind", "namespace"),
    [
        ("onebot.v11", "123", "user", "id"),
        ("onebot.v12.qq", "123", "user", "id"),
        ("feishu", "ou_alice", "user", "id"),
        ("discord", "456", "role", "id"),
        ("milky", None, "all", None),
    ],
)
def test_native_sdk_segments_retain_their_identity_in_history_projection(
    platform, target, kind, namespace
) -> None:
    """Interpret the actual persisted SDK shape without round-tripping an Event."""
    if platform == "onebot.v11":
        from nonebot.adapters.onebot.v11 import MessageSegment

        part = MessageSegment.at(123)
    elif platform == "onebot.v12.qq":
        from nonebot.adapters.onebot.v12 import MessageSegment

        part = MessageSegment.mention("123")
    elif platform == "feishu":
        from nonebot.adapters.feishu import MessageSegment

        part = MessageSegment.at("ou_alice")
    elif platform == "discord":
        from nonebot.adapters.discord import MessageSegment

        part = MessageSegment.mention_role(456)
    else:
        from nonebot.adapters.milky import MessageSegment

        part = MessageSegment.mention_all()
    native = part.get_message_class()(part)
    value = NewMessage(
        channel=ChannelKey(platform=platform, bot="bot", kind="group", target="room"),
        sender="author",
        direction="in",
        text="",
        segments=parts(native),
    )
    result = mentions(value)
    assert result.state == "complete" and not result.issues
    (found,) = result.value
    assert (found.kind, found.target, found.namespace) == (kind, target, namespace)


@pytest.mark.parametrize("platform", ["onebot.v11", "discord", "feishu"])
def test_media_projection_uses_actual_sdk_fields_without_resolving_content(
    platform,
) -> None:
    """Retain genuine opaque keys and explicit URLs through native serialization."""
    from apeiria.messaging import project

    if platform == "onebot.v11":
        from nonebot.adapters.onebot.v11 import MessageSegment

        part = MessageSegment.image("opaque-key")
    elif platform == "discord":
        from nonebot.adapters.discord import MessageSegment

        part = MessageSegment.attachment("report.pdf", url="https://example.com/report")
    else:
        from nonebot.adapters.feishu import MessageSegment

        part = MessageSegment.image("opaque-key")
    value = NewMessage(
        channel=ChannelKey(platform=platform, bot="bot", kind="group", target="room"),
        direction="in",
        sender="author",
        text="",
        segments=parts(part.get_message_class()(part)),
    )
    result = project(value).media
    assert result.state == "complete"
    (found,) = result.value
    if platform == "discord":
        assert found.url and found.url.startswith("https://example.com/")
    else:
        assert found.id == "opaque-key" and found.url is None
    if platform == "discord":
        assert found.name == "report.pdf" and found.kind == "file"
