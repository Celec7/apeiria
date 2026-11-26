"""Register retained tool-result read and search tools."""

from apeiria.harness.tools.authoring import (
    Err,
    Ok,
    ToolContext,
    ToolFailure,
    ToolRegistry,
    ToolResult,
    ToolResultSearch,
    ToolResultSlice,
    bind,
)
from apeiria.harness.tools.ports import ContentPort

from .models import ReadToolResult, SearchToolResult


async def _read_result(
    arguments: ReadToolResult, context: ToolContext, content: ContentPort
) -> ToolResult[ToolResultSlice]:
    """Read only material held by the current persisted Run."""
    value = await content.read_tool_result(
        context.run_id,
        arguments.reference,
        start=arguments.start,
        length=arguments.length,
    )
    if value is None:
        return Err(
            ToolFailure(code="result_unavailable", message="工具结果已过期或不可用")
        )
    return Ok(value)


async def _search_result(
    arguments: SearchToolResult, context: ToolContext, content: ContentPort
) -> ToolResult[ToolResultSearch]:
    """Search only material held by the current persisted Run."""
    matches = await content.search_tool_result(
        context.run_id,
        arguments.reference,
        arguments.query,
        start=arguments.start,
        around=arguments.around,
    )
    if matches is None:
        return Err(
            ToolFailure(code="result_unavailable", message="工具结果已过期或不可用")
        )
    return Ok(matches)


def register(registry: ToolRegistry, content: ContentPort) -> None:
    """Declare retained-result tools behind the bound fact owner."""
    registry.tool(
        "read_tool_result",
        effects="read",
        description=(
            "Read a character range from a large result_ref returned by a tool in "
            "this Run. Use start and length to continue; length is at most 4096. "
            "This reads retained output and never reruns its originating tool."
        ),
    )(bind(_read_result, content=content))
    registry.tool(
        "search_tool_result",
        effects="read",
        description=(
            "Search text in a large result_ref returned by a tool in this Run. "
            "Returns up to four matching excerpts and a next character offset "
            "when more remain. It never reruns its originating tool."
        ),
    )(bind(_search_result, content=content))
