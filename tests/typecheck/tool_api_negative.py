"""Static negative examples for the typed native tool declaration.

This file is intentionally excluded from the default type check. Run it explicitly
to verify that the public decorator still rejects mismatched business values.
"""

from pydantic import BaseModel

from apeiria.harness.api import Ok, ToolContext, ToolResult, tool


class CountResult(BaseModel):
    """Describe a typed success value used by the negative samples."""

    characters: int


class Arguments(BaseModel):
    """Describe a typed input value used by the negative samples."""

    text: str


@tool("wrong_success", description="Reject a wrong success value.", effects="read")
async def wrong_success(
    arguments: Arguments,
    context: ToolContext,
) -> ToolResult[CountResult]:
    """Return a string where the declaration promises a model."""
    del arguments, context
    return Ok("not a CountResult")


@tool("wrong_context", description="Reject a wrong context type.", effects="read")
async def wrong_context(
    arguments: Arguments,
    context: str,
) -> ToolResult[CountResult]:
    """Declare an unsupported context parameter."""
    del arguments, context
    return Ok(CountResult(characters=1))
