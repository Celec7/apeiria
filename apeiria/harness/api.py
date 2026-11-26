"""Expose the finite native plugin contract for declaring Harness tools."""

from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel

from apeiria.harness.tools.authoring import (
    AgentRole,
    ConfirmedNotice,
    DeliveryObservation,
    DeliveryReceipt,
    Err,
    Notice,
    NoticeProvider,
    Ok,
    Result,
    ToolContext,
    ToolFailure,
    ToolObservation,
    ToolObservations,
    ToolRegistrationError,
    ToolResult,
)
from apeiria.harness.tools.declarations import declare as _declare

__all__ = [
    "AgentRole",
    "ConfirmedNotice",
    "DeliveryObservation",
    "DeliveryReceipt",
    "Err",
    "Notice",
    "NoticeProvider",
    "Ok",
    "Result",
    "ToolContext",
    "ToolFailure",
    "ToolObservation",
    "ToolObservations",
    "ToolRegistrationError",
    "ToolResult",
    "tool",
]


def tool[P: BaseModel, T: BaseModel](  # noqa: PLR0913 - one declarative contract.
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
    """Declare a native plugin tool from one fixed async function signature.

    Ownership comes from the handler's loaded native plugin. The input model and
    success output are inferred from annotations; effects, minimum role and
    review requirements are trusted plugin declarations. Decoration records a
    declaration only: it neither binds a live Harness nor starts model resources.
    Activation happens when Harness discovers the loaded owner. A non-plugin
    handler, invalid annotation or duplicate name fails during decoration.
    """

    def decorate(
        handler: Callable[[P, ToolContext], Awaitable[ToolResult[T]]],
    ) -> Callable[[P, ToolContext], Awaitable[ToolResult[T]]]:
        """Retain the validated declaration without wrapping the business function."""
        _declare(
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
