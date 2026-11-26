"""Verify memory visibility, reminders and retrieval scope."""

from apeiria.db import Database, initialize
from apeiria.messaging import (
    ChannelKey,
    NewMessage,
)
from apeiria.messaging.messages import Messages

GROUP = ChannelKey(platform="onebot", bot="bot", kind="group", target="room")
PRIVATE = ChannelKey(platform="onebot", bot="bot", kind="private", target="alice")


async def test_retrieval_search_backfills_and_never_crosses_scope(tmp_path) -> None:
    """Keep keyword search scoped to one channel and optional sender."""
    from apeiria.harness.tools import Tools
    from apeiria.retrieval.index import Retrieval
    from tests.support.builtin_tools import register as register_builtin

    path = tmp_path / "retrieval.sqlite"
    initialize(path)
    database = Database(path)
    await database.open()
    messages = Messages(database.gate)
    channel_key = ChannelKey(
        platform="webchat", bot="webchat", kind="group", target="room"
    )
    other_key = ChannelKey(
        platform="webchat", bot="webchat", kind="group", target="other"
    )
    try:
        channel = await messages.ensure_channel(channel_key)
        other = await messages.ensure_channel(other_key)
        await messages.record(
            NewMessage(
                channel=channel_key,
                direction="in",
                sender="alice",
                sender_kind="user",
                text="上周 issue-42 修好了",
                external_id="1",
            )
        )
        await messages.record(
            NewMessage(
                channel=channel_key,
                direction="in",
                sender="bob",
                sender_kind="user",
                text="今天讨论 issue-42 的复现步骤",
                external_id="2",
            )
        )
        await messages.record(
            NewMessage(
                channel=channel_key,
                direction="in",
                sender="alice",
                sender_kind="user",
                text="午饭吃面",
                external_id="3",
            )
        )
        await messages.record(
            NewMessage(
                channel=channel_key,
                direction="in",
                sender="bob",
                sender_kind="user",
                text="周一看了旧日志",
                external_id="4",
            )
        )
        await messages.record(
            NewMessage(
                channel=other_key,
                direction="in",
                sender="alice",
                sender_kind="user",
                text="issue-42 在另一个频道",
                external_id="4",
            )
        )
        retrieval = Retrieval(database.gate, messages)
        assert not (await retrieval.sync(channel.id, limit=2)).complete
        assert not (await retrieval.sync(channel.id, limit=2)).complete
        assert (await retrieval.sync(channel.id, limit=2)).complete
        result = await retrieval.search(channel.id, "issue-42", limit=5)
        alice = await retrieval.search(channel.id, "issue-42", limit=5, sender="alice")
        tools = Tools()
        register_builtin(tools, retrieval=retrieval)
        schemas = {
            item.name: item for item in (await tools.snapshot({"apeiria"})).schemas
        }
        assert {hit.sender for hit in result.hits} == {"alice", "bob"}
        assert [hit.score for hit in result.hits] == sorted(
            (hit.score for hit in result.hits), reverse=True
        )
        assert all(hit.reference.channel_id == channel.id for hit in result.hits)
        assert [hit.sender for hit in alice.hits] == ["alice"]
        assert "issue-42" in set(result.terms)
        assert "另一个频道" not in " ".join(hit.excerpt for hit in result.hits)
        assert other.id != channel.id
        assert {"search_history", "read_history", "analyze_history"}.issubset(schemas)
    finally:
        await database.close()
