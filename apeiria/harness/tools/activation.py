"""Deliver scoped AI output at the native platform boundary."""

from typing import Literal

import nonebot

from apeiria.access import Context as AccessContext
from apeiria.access.service import Access
from apeiria.harness.tools.authoring import ToolContext
from apeiria.harness.types import Invocation

__all__ = [
    "PluginPolicy",
    "tool_owners",
]


def tool_owners() -> tuple[str, ...]:
    """Select loaded native owners without importing or activating any plugin."""
    return ("apeiria", *sorted(p.module_name for p in nonebot.get_loaded_plugins()))


class PluginPolicy:
    """Recheck loaded ownership and scoped application access before tool execution."""

    def __init__(self, access: Access) -> None:
        """Bind the existing policy owner without adding an authorization store."""
        self._access = access

    async def __call__(
        self, invocation: Invocation, context: ToolContext
    ) -> Literal["allow", "deny"]:
        """Require access for every human source without combining their rights."""
        if invocation.owner in {"apeiria", "apeiria.background"}:
            return "allow"
        plugin = nonebot.get_plugin_by_module_name(invocation.owner)
        if plugin is None or plugin.module_name != invocation.owner:
            return "deny"
        snapshot = await self._access.snapshot()
        found = False
        references = (*context.inputs, *(task.source for task in context.tasks))
        for reference in references:
            message = await context.messages.read(reference)
            if (
                message.direction != "in"
                or message.sender_kind != "user"
                or message.origin.kind not in {"human", "unknown"}
            ):
                continue
            found = True
            scope = AccessContext(
                platform=context.channel.platform,
                bot=context.channel.bot,
                kind=context.channel.kind,
                parent=context.channel.parent,
                channel=context.channel.target,
                user=message.sender,
            )
            if not snapshot.decide(plugin.module_name, scope).allowed:
                return "deny"
        return "allow" if found else "deny"
