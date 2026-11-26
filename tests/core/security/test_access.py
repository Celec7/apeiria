"""Verify authentication, access, claims and secret boundaries."""

import pytest

from apeiria.access import Context, Rule, Scope, Snapshot
from apeiria.platforms import (
    PlatformIdentity,
    adapter_namespace,
    is_registered_platform,
    platform_for_adapter,
)

SUDO_SETUP = """
from nonebot import on_command

probe = on_command("sudo-probe", block=True)

@probe.handle()
async def probe_target():
    await probe.finish("probed")
"""


def test_access_policy_fqid_precedence() -> None:
    """Let a scoped allow override deny while pause and unresolved still win."""
    context = Context(
        platform="satori.discord",
        bot="discord:bot",
        kind="channel",
        parent="guild-a",
        channel="room",
        user="alice",
    )
    deny = Rule(id="everyone", plugin="plugins.echo", action="deny")
    allow = Rule(
        id="alice",
        plugin="plugins.echo",
        action="allow",
        scope=Scope(platform="satori.discord", user="alice"),
    )
    for rules in ((deny, allow), (allow, deny)):
        policy = Snapshot(revision=4, rules=rules)
        decision = policy.decide("plugins.echo", context)
        assert decision.allowed and decision.reason == "allow"
        assert decision.rules == ("alice",)
        assert (
            policy.decide(
                "plugins.echo", context.model_copy(update={"user": "bob"})
            ).reason
            == "deny"
        )
        paused = policy.model_copy(update={"paused": ("plugins.echo",)})
        assert paused.decide("plugins.echo", context).reason == "paused"
        assert policy.decide("plugins.other", context).reason == "default"

    unresolved = Snapshot(
        revision=1,
        rules=(
            Rule(
                id="deny",
                action="deny",
                scope=Scope(platform="satori.discord", channel="room"),
            ),
        ),
    )
    unknown = Context(platform="satori.discord", bot="discord:bot")
    assert not unresolved.decide("plugins.echo", unknown).allowed
    assert unresolved.decide("plugins.echo", unknown).reason == "unresolved"


async def test_access_policy_persists_and_rejects_stale_revision(tmp_path) -> None:
    """Serialize competing policy drafts and reopen the committed snapshot."""
    import asyncio

    from apeiria.access import AccessConflictError, Policy
    from apeiria.access.service import Access
    from apeiria.db import Database, initialize

    path = tmp_path / "access.sqlite"
    initialize(path)
    database = Database(path)
    try:
        access = Access(database.gate)
        results = await asyncio.gather(
            access.save(Policy(paused=("plugins.first",)), expected_revision=0),
            access.save(Policy(paused=("plugins.second",)), expected_revision=0),
            return_exceptions=True,
        )
        assert sum(isinstance(item, AccessConflictError) for item in results) == 1
        snapshot = await access.snapshot()
        assert snapshot.revision == 1 and len(snapshot.paused) == 1
    finally:
        await database.close()
    reopened = Database(path)
    try:
        assert await Access(reopened.gate).snapshot() == snapshot
    finally:
        await reopened.close()


def test_adapter_namespace_and_fqid() -> None:
    """Keep equal physical IDs separate across protocol namespaces."""
    v11 = PlatformIdentity.parse("onebot.v11:10001")
    v12 = PlatformIdentity.parse("onebot.v12:10001")
    assert str(v11) == "onebot.v11:10001"
    assert v11 != v12
    for value in ("10001", ":10001", "onebot:", "onebot:a:b"):
        with pytest.raises(ValueError):
            PlatformIdentity.parse(value)
    assert platform_for_adapter("OneBot V11") == "onebot.v11"
    assert platform_for_adapter("OneBot V12") == "onebot.v12"
    assert platform_for_adapter("Satori", "discord") == "satori.discord"
    assert adapter_namespace("OneBot V11") == "onebot.v11"
    assert is_registered_platform("onebot.v11")
    assert not is_registered_platform("onebot")
    assert not is_registered_platform("custom-platform")
