"""Exercise command isolation using the real native dispatcher in a fresh process."""

import asyncio
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import nonebot
import pytest
from nonebot.adapters import Adapter as BaseAdapter
from nonebot.matcher import DEFAULT_PROVIDER_CLASS, Matcher, matchers
from nonebot.message import handle_event
from nonebot.permission import SUPERUSER, Permission
from nonebot.rule import Rule

from apeiria.messaging import (
    ChannelKey,
    MessageError,
    current_origin,
    is_internal_input,
)
from apeiria.messaging.native.dispatch import available, dispatch, install
from apeiria.superusers.native import install as install_superusers
from apeiria.superusers.service import Superusers
from apeiria.webchat.bot import Bot
from apeiria.webchat.event import Event
from apeiria.webchat.message import Message


async def reject(bot: Bot, event: Event) -> bool:
    """Make the prebuilt combined permission depend only on native SUPERUSER."""
    del bot, event
    return False


PREBUILT_PERMISSION = SUPERUSER | Permission(reject)


class Adapter(BaseAdapter):
    """Accept native replies without using a real platform or shared data directory."""

    @classmethod
    def get_name(cls) -> str:
        """Use the concrete WebChat Bot's native adapter namespace."""
        return "WebChat"

    async def _call_api(self, _bot, _api: str, **_data: Any) -> dict[str, str]:
        """Confirm a local send while leaving dispatch and permissions unmodified."""
        return {"message_id": "1"}


def event(text: str, actor: str = "alice") -> Event:
    """Construct only native event values used by the isolated boundary test."""
    return Event(
        message_id=1,
        channel_id=1,
        channel=ChannelKey(platform="webchat", bot="bot", kind="private", target=actor),
        self_id="bot",
        time=0,
        message=Message(text),
    )


async def check_concurrent_waits(bot: Bot) -> None:  # noqa: PLR0915 - owned race barriers.
    """Retain concurrent real waits while discarding all generated wait state."""
    real = nonebot.on_command("wait", priority=2, block=True)
    bridge = nonebot.on_command("bridge", priority=2, block=True)
    observations = []
    entered = asyncio.Event()
    release = asyncio.Event()
    late = asyncio.Event()
    background: list[asyncio.Task[None]] = []

    @real.handle()
    async def start_real() -> None:
        """Create a real wait that intentionally does not constrain its session."""
        await real.pause("real wait")

    @real.handle()
    async def end_real(event: Event) -> None:
        """Observe exactly the real reply consumed by the saved Matcher."""
        observations.append(event.get_plaintext())

    @real.permission_updater
    async def open_permission() -> Permission:
        """Model a native plugin with a permissive custom waiting permission."""
        return Permission()

    async def escaped_task() -> None:
        """Attempt late registration under the command's inherited ContextVar."""
        await late.wait()
        with pytest.raises(MessageError, match="Matcher 视图"):
            Matcher.new("message", temp=True)
        observations.append("late matcher blocked")

    @bridge.handle()
    async def start_bridge(event: Event) -> None:
        """Hold native dispatch while unrelated real events arrive concurrently."""
        assert is_internal_input()
        assert current_origin().ref == "command:fixture"
        assert not available()
        with pytest.raises(MessageError):
            await dispatch(bot, event, "nested")
        await handle_event(bot, event)
        background.append(asyncio.create_task(escaped_task()))
        entered.set()
        await release.wait()
        await bridge.pause("bridge wait")

    @bridge.permission_updater
    async def open_bridge_permission() -> Permission:
        """Create a generated wait that would otherwise capture any real reply."""
        return Permission()

    await handle_event(bot, event("/wait"))
    real_waiter = next(m for group in matchers.values() for m in group if m.temp)
    assert not real_waiter.permission.checkers
    task = asyncio.create_task(dispatch(bot, event("/bridge"), "command:fixture"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        await handle_event(bot, event("real answer"))
        assert observations == ["real answer"]
        await handle_event(bot, event("/wait"))
        replacement = next(m for group in matchers.values() for m in group if m.temp)
        assert replacement is not real_waiter
        release.set()
        observed = await asyncio.wait_for(task, 2)
        assert observed.completed == 1
        assert observed.waiting == observed.registrations == 1
        assert observed.background == 1
        assert not observed.failed
        assert [m for group in matchers.values() for m in group if m.temp] == [
            replacement
        ]
        late.set()
        await asyncio.gather(*background)
        await handle_event(bot, event("second real answer"))
        assert observations == [
            "real answer",
            "late matcher blocked",
            "second real answer",
        ]
        assert not [m for group in matchers.values() for m in group if m.temp]
    finally:
        release.set()
        late.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, *background, return_exceptions=True)
        real.destroy()
        bridge.destroy()


async def check_native_permissions_and_failures(bot: Bot) -> None:
    """Native permissions, priorities and failures remain owned by NoneBot."""
    observed = []
    privileged = nonebot.on_command("privileged", permission=SUPERUSER, block=True)
    combined = nonebot.on_command(
        "combined", permission=PREBUILT_PERMISSION, block=True
    )
    combined_fallback = nonebot.on_command("combined", priority=10)
    later = nonebot.on_command("privileged", priority=10)
    failure = nonebot.on_command("failure", block=True)

    @privileged.handle()
    async def accepted() -> None:
        """Observe actual native SUPERUSER authorization before any business work."""
        observed.append("privileged")

    @later.handle()
    async def fallback() -> None:
        """Observe priority continuation only when the first rule is unauthorized."""
        observed.append("fallback")

    @combined.handle()
    async def accepted_combined() -> None:
        """Observe a prebuilt Permission using the patched native checker."""
        observed.append("combined")

    @combined_fallback.handle()
    async def fallback_combined() -> None:
        """Observe the continuation when the prebuilt permission denies."""
        observed.append("combined-fallback")

    @failure.handle()
    async def fails() -> None:
        """Let the native dispatcher contain a real handler exception."""
        raise RuntimeError

    denied = await dispatch(bot, event("/privileged"), "command:denied")
    assert denied.completed == 1 and observed == ["fallback"]
    allowed = await dispatch(bot, event("/privileged", "owner"), "command:allowed")
    assert allowed.completed == 1 and observed == ["fallback", "privileged"]
    denied_combined = await dispatch(bot, event("/combined"), "command:combined-denied")
    assert denied_combined.completed == 1 and observed[-1] == "combined-fallback"
    accepted_combined_result = await dispatch(
        bot, event("/combined", "owner"), "command:combined-allowed"
    )
    assert accepted_combined_result.completed == 1 and observed[-1] == "combined"
    failed = await dispatch(bot, event("/failure"), "command:failed")
    assert failed.completed == 1 and failed.failed
    absent = await dispatch(bot, event("/absent"), "command:absent")
    assert absent.completed == absent.candidates == 0
    for matcher in (privileged, combined, combined_fallback, later, failure):
        matcher.destroy()


async def check_cancellation(bot: Bot) -> None:
    """Close the generated view after cancellation without declaring effects undone."""
    blocked = nonebot.on_command("blocked", block=True)
    entered = asyncio.Event()
    released = asyncio.Event()

    @blocked.handle()
    async def wait() -> None:
        """Expose a cancellation point while native dispatch owns a handler."""
        entered.set()
        await released.wait()

    task = asyncio.create_task(dispatch(bot, event("/blocked"), "command:cancelled"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        assert available() and not is_internal_input()
        assert blocked in matchers[blocked.priority]
    finally:
        released.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        blocked.destroy()


async def check_rule_cancellation_keeps_unrelated_work(bot: Bot) -> None:
    """Cancel a shielded native rule without cancelling another real dispatch."""
    entered = asyncio.Event()
    real_entered = asyncio.Event()
    release = asyncio.Event()
    real_completed = []

    async def pending_rule(event: Event) -> bool:
        """Block before run preprocessors, where no handler task has been observed."""
        if event.get_plaintext() != "/rule":
            return False
        entered.set()
        await release.wait()
        return True

    pending = nonebot.on_message(rule=Rule(pending_rule), priority=1)
    real = nonebot.on_command("live", priority=2, block=True)

    @real.handle()
    async def live() -> None:
        """Keep unrelated real business work live across generated cancellation."""
        real_entered.set()
        await release.wait()
        real_completed.append("done")

    actual = asyncio.create_task(handle_event(bot, event("/live")))
    generated = asyncio.create_task(dispatch(bot, event("/rule"), "command:rule"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        await asyncio.wait_for(real_entered.wait(), 2)
        generated.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(generated, 2)
        assert not actual.done() and not actual.cancelling()
        release.set()
        await asyncio.wait_for(actual, 2)
        assert real_completed == ["done"]
    finally:
        release.set()
        for task in (actual, generated):
            if not task.done():
                task.cancel()
        await asyncio.gather(actual, generated, return_exceptions=True)
        pending.destroy()
        real.destroy()


async def check_cancellation_budget(bot: Bot) -> None:
    """Return from dispatch even while a scoped plugin task defers cancellation."""
    blocked = nonebot.on_command("deferred-cancel", block=True)
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    release = asyncio.Event()
    children: list[asyncio.Task[None]] = []

    async def deferred() -> None:
        try:
            entered.set()
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            await release.wait()

    @blocked.handle()
    async def wait() -> None:
        children.append(asyncio.create_task(deferred()))
        await release.wait()

    task = asyncio.create_task(
        dispatch(bot, event("/deferred-cancel"), "command:deferred")
    )
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        await asyncio.wait_for(cancelled.wait(), 2)
        with pytest.raises(asyncio.CancelledError):
            async with asyncio.timeout(2):
                await asyncio.shield(task)
        assert not children[0].done()
    finally:
        release.set()
        await asyncio.gather(task, *children, return_exceptions=True)
        blocked.destroy()


async def check_responder_budget(bot: Bot) -> None:
    """Run no more business responders than the declared native dispatch budget."""
    completed = []

    async def only_limited(event: Event) -> bool:
        """Keep the budget test isolated from other native inputs."""
        return event.get_plaintext() == "/limited"

    async def handler() -> None:
        """Observe each business handler actually reached by native dispatch."""
        completed.append("done")

    responders = [
        nonebot.on_message(rule=Rule(only_limited), handlers=[handler])
        for _ in range(33)
    ]
    try:
        result = await dispatch(bot, event("/limited"), "command:limited")
        assert result.limited and result.candidates == 33
        assert result.completed == len(completed) == 32
    finally:
        for matcher in responders:
            matcher.destroy()


async def main() -> None:
    """Own all native global mutations inside a disposable Python process."""
    nonebot.init(_env_file=(), superusers={"owner"})
    install_superusers(Superusers(["webchat:owner"]))
    install()
    provider = matchers.provider
    install()
    assert matchers.provider is provider
    bot = Bot(Adapter(nonebot.get_driver()), "bot")
    await check_concurrent_waits(bot)
    await check_native_permissions_and_failures(bot)
    await check_cancellation(bot)
    await check_rule_cancellation_keeps_unrelated_work(bot)
    await check_cancellation_budget(bot)
    await check_responder_budget(bot)
    matchers.set_provider(DEFAULT_PROVIDER_CLASS)
    assert not available()
    with pytest.raises(MessageError):
        await dispatch(bot, event("/absent"), "command:replaced")

    class CustomProvider(DEFAULT_PROVIDER_CLASS):
        """Represent another extension's native matcher storage ownership."""

    matchers.set_provider(CustomProvider)
    provider = matchers.provider
    with pytest.raises(MessageError, match="自定义 MatcherProvider"):
        install()
    assert matchers.provider is provider


if __name__ == "__main__":
    asyncio.run(main())
