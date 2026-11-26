"""Expose native plugin help to the active Harness as read-only tools."""

from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from apeiria.harness.api import (
    Err,
    Ok,
    ToolContext,
    ToolFailure,
    ToolResult,
    tool,
)
from apeiria.messaging import Channel, Message

from .api import PluginDetails, PluginPage


class PluginDirectoryProvider(Protocol):
    """Expose Help's requester-scoped queries without coupling to its storage."""

    async def list(
        self,
        channel: Channel,
        requester: Message,
        *,
        query: str = "",
        offset: int = 0,
        limit: int = 20,
    ) -> PluginPage:
        """Return one bounded page of plugins visible to the request source."""
        ...

    async def get(
        self, channel: Channel, requester: Message, module: str
    ) -> PluginDetails | None:
        """Return exact plugin details only when visible to the request source."""
        ...


class FindPlugins(BaseModel):
    """Search visible native plugins with a bounded page size."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    query: str = Field(default="", max_length=128)
    offset: int = Field(default=0, ge=0, le=10_000)
    limit: int = Field(default=20, ge=1, le=50)


class PluginHelp(BaseModel):
    """Read plugin metadata and help using an exact native module identity."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    module: str = Field(min_length=1, max_length=512)


async def _requester(context: ToolContext) -> Message | None:
    """Resolve a persisted human source without accepting model-supplied identity."""
    for reference in reversed(context.inputs):
        message = await context.messages.read(reference)
        if (
            message.direction == "in"
            and message.sender_kind == "user"
            and message.origin.kind in {"human", "unknown"}
        ):
            return message
    return None


def register_plugin_info(provider: PluginDirectoryProvider) -> None:
    """Register read-only plugin search and help with the native Harness.

    Args:
        provider: The native help plugin's visibility-filtered directory.
    """

    @tool(
        "find_plugins",
        description=(
            "Search currently loaded, visible plugins by display name, module or "
            "description. Results are paged. Menu-specific overrides are marked; "
            "use a returned module value with plugin_help for full details."
        ),
        effects="read",
    )
    async def find(
        arguments: FindPlugins, context: ToolContext
    ) -> ToolResult[PluginPage]:
        """Return one bounded plugin page for the current persisted requester."""
        requester = await _requester(context)
        if requester is None:
            return Err(
                ToolFailure(
                    code="requester_unavailable",
                    message="当前执行没有可用于查询插件信息的用户消息",
                )
            )
        page = await provider.list(
            context.channel,
            requester,
            query=arguments.query,
            offset=arguments.offset,
            limit=arguments.limit,
        )
        return Ok(page)

    @tool(
        "plugin_help",
        description=(
            "Read one visible plugin by its exact module or native identity. "
            "Author metadata and usage, homepage, registered native command help, "
            "and custom menu overrides are returned as separate fields."
        ),
        effects="read",
    )
    async def read(
        arguments: PluginHelp, context: ToolContext
    ) -> ToolResult[PluginDetails]:
        """Return one plugin's metadata, usage, homepage and command help."""
        requester = await _requester(context)
        if requester is None:
            return Err(
                ToolFailure(
                    code="requester_unavailable",
                    message="当前执行没有可用于查询插件信息的用户消息",
                )
            )
        value = await provider.get(context.channel, requester, arguments.module)
        if value is None:
            return Err(
                ToolFailure(
                    code="plugin_not_visible",
                    message="未找到可见的精确插件模块；先查询插件目录。",
                )
            )
        return Ok(value)
