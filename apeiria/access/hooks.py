"""Apply response policy at native Matcher boundaries without replacing permissions."""

from contextlib import suppress

from nonebot.adapters import Bot, Event
from nonebot.exception import IgnoredException
from nonebot.log import logger
from nonebot.matcher import Matcher
from nonebot.message import run_preprocessor
from nonebot.params import Depends

from apeiria.access.service import Access
from apeiria.access.types import Context, Snapshot
from apeiria.messaging.adapters.registry import platform_key
from apeiria.messaging.native.route import physical_route

__all__ = ["context", "install"]


def context(bot: Bot, event: Event) -> Context:
    """Read available event routing without persistence, cache or profile RPCs."""
    route = physical_route(bot, event)
    if route is not None:
        return Context(
            platform=route.channel.platform,
            bot=route.channel.bot,
            kind=route.channel.kind,
            parent=route.channel.parent,
            channel=route.channel.target,
            user=event.get_user_id(),
        )
    from nonebot_plugin_alconna.uniseg import get_target
    from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed

    target = None
    with suppress(NotImplementedError, SerializeFailed):
        target = get_target(event, bot)
    if (
        target is not None
        and target.self_id is not None
        and target.self_id != bot.self_id
    ):
        reason = "Access target belongs to another bot"
        raise ValueError(reason)
    name = str(platform_key(bot))
    try:
        user = event.get_user_id() or None
    except ValueError, NotImplementedError:
        user = None
    kind = None
    parent = None
    destination = None
    if target is not None:
        kind = (
            "private"
            if target.private
            else "channel"
            if target.channel or target.parent_id
            else "group"
        )
        destination = target.id or None
        parent = target.parent_id or ("" if kind in {"private", "group"} else None)
    from apeiria.messaging.adapters.registry import default_registry

    try:
        boundary = default_registry.resolve(bot).observation
    except LookupError, ValueError:
        boundary = None
    if boundary is not None and boundary.supports("scene"):
        scene = boundary.scene(bot, event)
        if scene is not None:
            kind = scene.kind
            destination = scene.id
            parent = scene.parent
    return Context.model_validate(
        {
            "platform": name,
            "bot": bot.self_id,
            "kind": kind,
            "parent": parent,
            "channel": destination,
            "user": user,
        }
    )


def install(access: Access) -> None:
    """Bind one policy owner to native run checks and native dependency caching."""

    @run_preprocessor
    async def guard(
        matcher: Matcher,
        bot: Bot,
        event: Event,
        policy: Snapshot = Depends(access.snapshot),
    ) -> None:
        """Restrict matcher execution after native rules and permissions have passed."""
        plugin = matcher.plugin.module_name if matcher.plugin else None
        if not policy.applies(plugin):
            return
        decision = policy.decide(plugin, context(bot, event))
        if not decision.allowed:
            logger.info(
                "Access blocked {} for {} {}: {} (revision {}, rules {})",
                plugin,
                bot.type,
                bot.self_id,
                decision.reason,
                decision.revision,
                decision.rules,
            )
            reason = "blocked by plugin response policy"
            raise IgnoredException(reason)
