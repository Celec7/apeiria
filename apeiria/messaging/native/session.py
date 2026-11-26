"""Extract the message-relevant subset of Uninfo sessions without session caching."""

import asyncio
import time
from collections import OrderedDict
from contextlib import suppress
from typing import TYPE_CHECKING, cast
from urllib.parse import quote

from nonebot.log import logger

from apeiria.messaging.types import ChannelKey
from apeiria.platforms.identity import adapter_namespace

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event
    from nonebot_plugin_alconna.uniseg import Target
    from nonebot_plugin_uninfo import InfoFetcher, Scene, Session

    from apeiria.messaging.native.capture import Details

INFO_TIMEOUT = 2
WARNING_INTERVAL = 300
WARNING_LIMIT = 128
_warnings: OrderedDict[tuple[str, str], float] = OrderedDict()
# These Uninfo 0.11 suppliers read event fields only, without optional profile RPCs.
EVENT_SESSION_FAMILIES: frozenset[str] = frozenset()


def _warn_missing_scene(adapter: str, event: str) -> None:
    """Report unrecorded messages without accumulating per-user state or logs."""
    now = time.monotonic()
    key = (adapter, event)
    previous = _warnings.get(key)
    if previous is not None and now - previous < WARNING_INTERVAL:
        return
    _warnings[key] = now
    _warnings.move_to_end(key)
    if len(_warnings) > WARNING_LIMIT:
        _warnings.popitem(last=False)
    logger.warning(
        "Messaging could not resolve the session for {} {}; "
        "the message was not recorded and plugin processing continues. "
        "Further identical warnings are suppressed for {} seconds.",
        adapter,
        event,
        WARNING_INTERVAL,
    )


def _event_session(bot: Bot, event: Event) -> bool:
    """Read the platform boundary's event-only session capability."""
    from apeiria.messaging.adapters.registry import default_registry, platform_key

    try:
        boundary = default_registry.resolve(bot).observation
        return boundary.event_session(bot, event)
    except LookupError, ValueError:
        return platform_key(bot).family in EVENT_SESSION_FAMILIES


def self_id(bot: Bot) -> str:
    """Read physical identity without using Bot's dynamic API lookup."""
    getter = getattr(type(bot), "get_self_id", None)
    return getter(bot) if callable(getter) else bot.self_id


def _fetcher(bot: Bot) -> InfoFetcher | None:
    """Use Uninfo's selected provider without creating a second adapter registry."""
    from nonebot_plugin_uninfo.adapters import INFO_FETCHER_MAPPING, alter_get_fetcher

    return INFO_FETCHER_MAPPING.get(bot.type) or alter_get_fetcher(bot.type)


async def _fresh(fetcher: InfoFetcher, bot: Bot, event: Event) -> Session | None:
    """Read current supplier data only when the basic scene cannot be extracted.

    Uninfo 0.11's supplier/parse interface bypasses its unscoped session cache.
    Suppliers can perform read-only metadata calls, bounded by the lookup budget.
    """
    supplier = next(
        (
            fetcher.endpoint[cast("type[Event]", value)]
            for value in type(event).__mro__
            if value in fetcher.endpoint
        ),
        fetcher.wildcard,
    )
    if supplier is None:
        return None
    try:
        async with asyncio.timeout(INFO_TIMEOUT):
            return fetcher.parse(
                {**fetcher.supply_self(bot), **await supplier(bot, event)}
            )
    except NotImplementedError:
        return None


def _scene(target: Target) -> Scene:
    """Translate explicit native routing into Uninfo's minimal scene vocabulary."""
    from nonebot_plugin_uninfo import Scene, SceneType

    return Scene(
        id=target.id,
        type=SceneType.PRIVATE
        if target.private
        else SceneType.CHANNEL_TEXT
        if target.channel
        else SceneType.GROUP,
        parent=Scene(target.parent_id, SceneType.GUILD) if target.parent_id else None,
    )


async def extract(bot: Bot, event: Event, details: Details) -> Session | None:
    """Return one Uninfo identity/scene view without fetching optional profile data."""
    from nonebot_plugin_alconna.uniseg import get_target
    from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed
    from nonebot_plugin_uninfo import Session, User

    fetcher = _fetcher(bot)
    target = None
    if details.scene is None:
        with suppress(SerializeFailed, NotImplementedError):
            target = get_target(event=event, bot=bot)
    if (
        target is not None
        and target.self_id is not None
        and target.self_id != bot.self_id
    ):
        reason = "UniSeg returned a different bot destination"
        raise ValueError(reason)
    if _event_session(bot, event) or (
        details.scene is None
        and (target is None or (target.parent_id and not target.channel))
    ):
        value = await _fresh(fetcher, bot, event) if fetcher is not None else None
        if value is None:
            _warn_missing_scene(bot.type, type(event).__name__)
            return None
    else:
        basic = (
            fetcher.supply_self(bot)
            if fetcher is not None
            else {
                "self_id": bot.self_id,
                "adapter": bot.type,
                "scope": str(target.extra.get("scope", "")) if target else "",
            }
        )
        scene = details.scene
        if scene is None:
            assert target is not None
            scene = _scene(target)
        value = Session(
            self_id=basic["self_id"],
            adapter=basic["adapter"],
            scope=basic["scope"],
            scene=scene,
            user=User(event.get_user_id(), name=details.sender_name),
        )
    if value.self_id not in {bot.self_id, self_id(bot)} or value.adapter != bot.type:
        reason = "Uninfo returned a different bot or adapter"
        raise ValueError(reason)
    platforms = target.extra.get("platforms", ()) if target is not None else ()
    native = getattr(bot, "platform", None)
    if platforms:
        value.platform = set(platforms)
    elif value.platform is None and isinstance(native, str):
        value.platform = native
    return value


def channel(
    bot: Bot, scene: Scene, *, platform: str | set[str] | None = None
) -> ChannelKey:
    """Project only Uninfo's identity and scene facts into a durable address."""
    name = adapter_namespace(bot.type)
    platforms = {platform} if isinstance(platform, str) else platform
    if platforms:
        name += "." + "+".join(quote(item, safe="") for item in sorted(platforms))
    return ChannelKey(
        platform=name,
        bot=bot.self_id,
        kind="private"
        if scene.is_private
        else "group"
        if scene.is_group
        else "guild"
        if scene.is_guild
        else "channel",
        target=scene.id,
        parent=scene.parent.id if scene.parent else "",
    )
