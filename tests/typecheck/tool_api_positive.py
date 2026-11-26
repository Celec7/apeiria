"""Static positive example for the typed native tool declaration."""

from pydantic import BaseModel, Field

from apeiria.harness.api import (
    Err,
    Ok,
    ToolContext,
    ToolFailure,
    ToolResult,
    tool,
)


class CountText(BaseModel):
    """Describe the text to count."""

    text: str = Field(min_length=1, max_length=4096)


class CountResult(BaseModel):
    """Describe the character count."""

    characters: int = Field(ge=0)


@tool(
    "count_text",
    description="Count characters in the supplied text.",
    effects="read",
)
async def count_text(
    arguments: CountText,
    context: ToolContext,
) -> ToolResult[CountResult]:
    """Count characters without changing application state."""
    context.check()
    if not arguments.text:
        return Err(ToolFailure(code="empty", message="text is required"))
    return Ok(CountResult(characters=len(arguments.text)))
