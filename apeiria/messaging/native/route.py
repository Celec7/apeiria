"""Bind a physical route to an internal NoneBot dispatch."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from nonebot.adapters import Bot, Event

from apeiria.messaging.types import ChannelKey


@dataclass(frozen=True, slots=True)
class PhysicalRoute:
    """Identify the actual Bot and execution conversation of an internal event."""

    bot: Bot
    channel: ChannelKey


@dataclass(slots=True)
class _Dispatch:
    """Own a route only while the matching synthetic event is live."""

    bot: Bot
    event: Event
    route: PhysicalRoute
    active: bool = True


_dispatch: ContextVar[_Dispatch | None] = ContextVar(
    "apeiria_physical_route", default=None
)


@contextmanager
def bind_route(bot: Bot, event: Event, route: PhysicalRoute) -> Generator[None]:
    """Make a physical route available only to this Bot and event."""
    dispatch = _Dispatch(bot, event, route)
    token = _dispatch.set(dispatch)
    try:
        yield
    finally:
        dispatch.active = False
        _dispatch.reset(token)


def physical_route(bot: Bot, event: Event) -> PhysicalRoute | None:
    """Read the physical route for a live internal dispatch."""
    dispatch = _dispatch.get()
    if (
        dispatch is not None
        and dispatch.active
        and dispatch.bot is bot
        and dispatch.event is event
    ):
        return dispatch.route
    return None
