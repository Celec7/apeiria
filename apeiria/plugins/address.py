"""Keep native plugin identity and universal scene addressing consistent."""

import json
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

from apeiria.messaging.native.session import self_id  # noqa: F401 - re-exported plugin helper.

if TYPE_CHECKING:
    from nonebot.adapters import Bot
    from nonebot_plugin_alconna.uniseg import Target


def platform(bot: Bot, target: Target | None = None) -> str:
    """Name an adapter and its underlying platform without merging protocols."""
    name = {"OneBot V11": "onebot"}.get(bot.type, bot.type.lower().replace(" ", "."))
    native_platform = getattr(bot, "platform", None)
    subplatforms = sorted(
        target.extra.get("platforms", ())
        if target is not None
        else ([native_platform] if isinstance(native_platform, str) else [])
    )
    if subplatforms:
        name += "." + "+".join(quote(value, safe="") for value in subplatforms)
    return name


def kind(target: Target) -> Literal["private", "group", "channel"]:
    """Distinguish private, root shared and hierarchical shared destinations."""
    if target.private:
        return "private"
    return "channel" if target.channel or target.parent_id else "group"


def scope(bot: Bot, target: Target) -> str:
    """Build an explicit filter name with escaped parent and destination IDs."""
    path = "/".join(
        quote(value, safe="") for value in (target.parent_id, target.id) if value
    )
    if kind(target) == "channel":
        path = "channel:" + path
    return f"{platform(bot, target)}:{path}"


def scene(bot: Bot, target: Target) -> str:
    """Identify a rule scene without conflating private, group or channel IDs."""
    path = "/".join(
        quote(value, safe="") for value in (target.parent_id, target.id) if value
    )
    return f"{platform(bot, target)}:{kind(target)}:{path}"


def user(bot: Bot, target: Target, identity: str) -> str:
    """Identify a rule sender within its adapter and underlying platform."""
    return f"{platform(bot, target)}:user:{quote(identity, safe='')}"


def key(bot: Bot, target: Target) -> tuple[str, ...]:
    """Retain every routing dimension in independent state-key components."""
    return (
        bot.type,
        bot.self_id,
        str(target.extra.get("scope", "")),
        json.dumps(sorted(target.extra.get("platforms", ()))),
        kind(target),
        target.parent_id,
        target.id,
    )
