"""Collect side-effect-free public declarations until Harness activates them."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import nonebot
from pydantic import BaseModel

from .authoring import (
    AgentRole,
    NoticeProvider,
    ToolContext,
    ToolRegistrationError,
    ToolResult,
)
from .contract import ToolContractError, parse_tool_contract

_DECLARATIONS: dict[str, dict[str, ToolDeclaration]] = {}


@dataclass(frozen=True, slots=True)
class ToolDeclaration:
    """Retain one validated, not-yet-active tool declaration."""

    owner: str
    name: str
    description: str
    handler: Callable[..., Any]
    effects: Literal["read", "action"]
    required_role: AgentRole | Callable[[Any], AgentRole]
    review: bool | Callable[[Any], bool]
    render: Callable[[Any], str] | None
    background: bool
    repeatable: bool
    exclusive: bool
    available: bool | Callable[[], Awaitable[bool]]
    notice: NoticeProvider[Any] | None


def plugin_owner(handler: Callable[..., Any]) -> str:
    """Resolve one handler's loaded native owner without binding a Harness."""
    plugin = nonebot.get_plugin_by_module_name(handler.__module__)
    if plugin is None:
        reason = "工具 handler 必须属于已加载的原生插件"
        raise ToolRegistrationError(reason)
    return plugin.module_name


def declare[P: BaseModel, T: BaseModel](  # noqa: PLR0913 - declarative fields.
    name: str,
    *,
    description: str,
    handler: Callable[[P, ToolContext], Awaitable[ToolResult[T]]],
    effects: Literal["read", "action"],
    required_role: AgentRole | Callable[[P], AgentRole] = "user",
    review: bool | Callable[[P], bool] = False,
    render: Callable[[T], str] | None = None,
    background: bool = False,
    repeatable: bool = False,
    exclusive: bool = False,
    available: bool | Callable[[], Awaitable[bool]] = True,
    notice: NoticeProvider[P] | None = None,
) -> str:
    """Retain one declaration for activation, without touching a live Harness."""
    try:
        parse_tool_contract(name, handler)
    except ToolContractError as exc:
        raise ToolRegistrationError(str(exc)) from exc
    owner = plugin_owner(handler)
    declarations = _DECLARATIONS.setdefault(owner, {})
    previous = declarations.get(name)
    if previous is not None and previous.handler is handler:
        reason = f"工具 {owner}:{name} 已经声明"
        raise ToolRegistrationError(reason)
    declarations[name] = ToolDeclaration(
        owner=owner,
        name=name,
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
    return owner


def declarations(owner: str) -> tuple[ToolDeclaration, ...]:
    """Return one owner's declarations in stable name order."""
    return tuple(
        sorted(_DECLARATIONS.get(owner, {}).values(), key=lambda item: item.name)
    )


def fingerprint(owner: str) -> tuple[tuple[Any, ...], ...]:
    """Identify declaration changes without comparing handler bodies."""
    return tuple(
        (
            item.name,
            id(item.handler),
            item.effects,
            item.background,
            item.repeatable,
            item.exclusive,
            id(item.required_role),
            id(item.review),
            id(item.render),
            id(item.available),
            id(item.notice),
        )
        for item in declarations(owner)
    )
