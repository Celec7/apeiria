"""Bind the public declaration protocol to one trusted owner registry."""

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

if TYPE_CHECKING:
    from .authoring import AgentRole, NoticeProvider, ToolContext, ToolResult
    from .definitions import Tools


class OwnerRegistry:
    """Declare tools for one application owner without exposing ``Tools``."""

    def __init__(self, tools: Tools, owner: str) -> None:
        """Bind the internal directory to one fixed owner."""
        self._tools = tools
        self._owner = owner

    @property
    def owner(self) -> str:
        """Return the owner applied to every declaration from this registry."""
        return self._owner

    def tool[P: BaseModel, T: BaseModel](  # noqa: PLR0913 - declarative fields.
        self,
        name: str,
        *,
        description: str,
        effects: Literal["read", "action"],
        required_role: AgentRole | Callable[[P], AgentRole] = "user",
        review: bool | Callable[[P], bool] = False,
        render: Callable[[T], str] | None = None,
        background: bool = False,
        repeatable: bool = False,
        exclusive: bool = False,
        available: bool | Callable[[], Awaitable[bool]] = True,
        notice: NoticeProvider[P] | None = None,
    ) -> Callable[
        [Callable[[P, ToolContext], Awaitable[ToolResult[T]]]],
        Callable[[P, ToolContext], Awaitable[ToolResult[T]]],
    ]:
        """Declare one typed tool and return the original handler."""

        def decorate(
            handler: Callable[[P, ToolContext], Awaitable[ToolResult[T]]],
        ) -> Callable[[P, ToolContext], Awaitable[ToolResult[T]]]:
            """Publish the declaration and retain the business function."""
            self._tools.register_result(
                self._owner,
                name,
                description=description,
                handler=handler,
                effects=effects,
                required_role=required_role,
                review=review,
                render=render,
                background=background,
                repeatable=repeatable,
                exclusive=exclusive,
                available=available,
                notice=notice,
            )
            return handler

        return decorate
