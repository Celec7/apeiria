"""Register raw execution-ABI tools for focused tests, not application code."""

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel

from apeiria.harness.tools import AgentRole, ToolContext, ToolOutput, Tools


def register(  # noqa: PLR0913 - mirrors the removed test-only catalog ABI.
    tools: Tools,
    owner: str,
    name: str,
    *,
    description: str,
    parameters: type[BaseModel],
    handler: Callable[[Any, ToolContext], Awaitable[ToolOutput]],
    effects: Literal["read", "action"],
    output: type[BaseModel] | None = None,
    required_role: AgentRole | Callable[[Any], AgentRole] = "user",
    review: bool | Callable[[Any], bool] = False,
    render: Callable[[ToolOutput], str] | None = None,
    background: bool = False,
    repeatable: bool = False,
    exclusive: bool = False,
    available: bool | Callable[[], Awaitable[bool]] = True,
) -> str:
    """Install one raw declaration through the private execution helper."""
    return tools._register(
        owner,
        name,
        description=description,
        parameters=parameters,
        handler=handler,
        effects=effects,
        output=output,
        required_role=required_role,
        review=review,
        render=render,
        background=background,
        repeatable=repeatable,
        control=None,
        exclusive=exclusive,
        available=available,
    )
