"""Describe native relay sources using only data present in the event."""

from nonebot.adapters import Bot, Event
from nonebot_plugin_alconna.uniseg import Target

from apeiria.plugins import address


def _name(value: object, *fields: str) -> str | None:
    """Read one bounded display name without requesting platform profiles."""
    for field in fields:
        name = getattr(value, field, None)
        if isinstance(name, str) and (name := " ".join(name.split())):
            return name[:128]
    return None


def _display(identity: str, name: str | None) -> str:
    """Retain the platform identity even when a display name is available."""
    return f"{name}（{identity}）" if name and name != identity else identity


def describe(bot: Bot, event: Event, target: Target) -> str:
    """Describe the originating platform, conversation and sender without I/O."""
    identity = event.get_user_id()
    name = (
        _name(getattr(event, "sender", None), "card", "nickname", "nick", "name")
        or _name(getattr(event, "member", None), "nick", "name")
        or _name(getattr(event, "user", None), "nick", "name")
    )
    kind = address.kind(target)
    if kind == "private":
        scene = "私聊"
    elif kind == "group":
        group = _name(event, "group_name") or _name(
            getattr(event, "group", None), "name"
        )
        scene = f"群 {_display(target.id, group)}"
    else:
        parent = _name(getattr(event, "guild", None), "name")
        channel = _name(getattr(event, "channel", None), "name")
        path = (
            f"{_display(target.parent_id, parent)}/" if target.parent_id else ""
        ) + _display(target.id, channel)
        scene = f"频道 {path}"
    return (
        f"来自 {address.platform(bot, target)} Bot {bot.self_id} {scene}"
        f" 用户 {_display(identity, name)} 留言：\n"
    )
