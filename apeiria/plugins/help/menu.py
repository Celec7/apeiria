"""Select visible native plugins for the help menu."""

import sys

from nonebot.adapters import Bot, Event
from nonebot.permission import SUPERUSER
from nonebot.plugin import Plugin

from apeiria.access import Snapshot
from apeiria.access.hooks import context
from apeiria.access.service import Access

from .discover import active_matchers, has_visible_entries

_access: Access | None = None


def bind_access(access: Access) -> None:
    """Bind optional application controls without replacing native visibility checks."""
    global _access  # noqa: PLW0603 - one native help plugin per application.
    _access = access


async def policy() -> Snapshot | None:
    """Read a single committed policy for the complete menu render."""
    return await _access.snapshot() if _access else None


def permitted(
    plugin: Plugin, bot: Bot, event: Event, snapshot: Snapshot | None
) -> bool:
    """Reuse the same Access decision as execution without probing permissions."""
    return (
        snapshot is None
        or not snapshot.applies(plugin.module_name)
        or snapshot.decide(plugin.module_name, context(bot, event)).allowed
    )


def _names(plugin: Plugin) -> set[str]:
    """Return exact native and display identities without importing candidates."""
    names = {plugin.id_, plugin.module_name}
    if plugin.metadata:
        names.add(plugin.metadata.name)
    return names


def _visible(plugin: Plugin, bot: Bot, *, owner: bool, hidden: set[str]) -> bool:
    """Filter declared visibility and adapter support without probing permissions."""
    metadata = plugin.metadata
    if hidden.intersection(_names(plugin)):
        return False
    interactive = [
        matcher
        for matcher in active_matchers()
        if matcher.plugin_id == plugin.id_ and has_visible_entries(matcher)
    ]
    if (
        not owner
        and interactive
        and all(
            matcher.permission.checkers == SUPERUSER.checkers for matcher in interactive
        )
    ):
        return False
    if metadata is not None and metadata.type == "library":
        return False
    if metadata is None or metadata.supported_adapters is None:
        return True
    for spec in metadata.supported_adapters:
        module_name, _, name = spec.partition(":")
        module_name = module_name.replace("~", "nonebot.adapters.", 1)
        module = sys.modules.get(module_name)
        adapter = vars(module).get(name or "Adapter") if module is not None else None
        if isinstance(adapter, type) and isinstance(bot.adapter, adapter):
            return True
    return False
