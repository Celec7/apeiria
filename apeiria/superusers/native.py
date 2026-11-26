"""Bridge canonical superuser checks to NoneBot's native permission API."""

from collections.abc import Iterator
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any

from nonebot import get_driver
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from nonebot.permission import SuperUser

from apeiria.messaging.native.route import physical_route
from apeiria.platforms import PlatformIdentity, platform_for_adapter
from apeiria.superusers.service import Superusers

_authority: Superusers | None = None
_scope: ContextVar[_EventScope | None] = ContextVar(
    "apeiria_superuser_scope", default=None
)
_matcher_hooks_installed = False


@dataclass
class _EventScope:
    """Track whether an inherited event context still belongs to live dispatch."""

    bot: Bot
    active: bool = True


class _ScopedSuperusers(set[str]):
    """Expose canonical grants and resolve legacy bare-ID reads in event scope."""

    def __contains__(self, value: object) -> bool:
        """Resolve an unqualified ID only for the active physical platform."""
        authority = _authority
        if authority is None or not isinstance(value, str):
            return False
        try:
            if authority.allows(PlatformIdentity.parse(value)):
                return True
        except ValueError:
            pass
        scope = _scope.get()
        if not scope or not scope.active or not value or ":" in value:
            return False
        try:
            platform = platform_for_adapter(
                scope.bot.type, getattr(scope.bot, "platform", None)
            )
            return authority.allows(PlatformIdentity(platform, value))
        except AttributeError, ValueError:
            return False

    def __iter__(self) -> Iterator[str]:
        """Iterate canonical values, independent of the current event scope."""
        if _authority is None:
            return iter(())
        return iter(tuple(map(str, _authority.identities())))

    def __len__(self) -> int:
        """Return the number of canonical grants in the current snapshot."""
        return len(_authority.identities()) if _authority is not None else 0

    def copy(self) -> set[str]:
        """Return a normal snapshot of the canonical identities at copy time."""
        return {identity for identity in self}  # noqa: C416 - preserve proxy iteration.


def _bind(bot: Bot, event: Event) -> tuple[_EventScope, Token[_EventScope | None]]:
    """Set one active scope token for a native permission or handler call."""
    route = physical_route(bot, event)
    value = _EventScope(route.bot if route is not None else bot)
    return value, _scope.set(value)


def _release(value: _EventScope, token: Token[_EventScope | None]) -> None:
    """Invalidate child-task copies before restoring the parent native scope."""
    value.active = False
    _scope.reset(token)


def _install_matcher_scopes() -> None:
    """Bind native rule, permission, and handler execution to event lifetime."""
    global _matcher_hooks_installed  # noqa: PLW0603 - one native hook per process.
    if _matcher_hooks_installed:
        return

    check_perm = Matcher.__dict__["check_perm"].__func__
    check_rule = Matcher.__dict__["check_rule"].__func__
    simple_run = Matcher.simple_run

    async def scoped_check_perm(
        cls: type[Matcher], bot: Bot, event: Event, *args: Any, **kwargs: Any
    ) -> bool:
        """Expose the physical event while native permissions execute."""
        scope, token = _bind(bot, event)
        try:
            return await check_perm(cls, bot, event, *args, **kwargs)
        finally:
            _release(scope, token)

    async def scoped_check_rule(
        cls: type[Matcher], bot: Bot, event: Event, *args: Any, **kwargs: Any
    ) -> bool:
        """Expose the physical event while native rules execute."""
        scope, token = _bind(bot, event)
        try:
            return await check_rule(cls, bot, event, *args, **kwargs)
        finally:
            _release(scope, token)

    async def scoped_simple_run(
        self: Matcher, bot: Bot, event: Event, *args: Any, **kwargs: Any
    ) -> Any:
        """Expose the physical event while native Matcher handlers execute."""
        scope, token = _bind(bot, event)
        try:
            return await simple_run(self, bot, event, *args, **kwargs)
        finally:
            _release(scope, token)

    type.__setattr__(Matcher, "check_perm", classmethod(scoped_check_perm))
    type.__setattr__(Matcher, "check_rule", classmethod(scoped_check_rule))
    Matcher.simple_run = scoped_simple_run
    _matcher_hooks_installed = True


def install(authority: Superusers) -> None:
    """Bind NoneBot's existing SUPERUSER checker to application authority.

    Args:
        authority: The application-wide source of current superuser grants.
    """
    global _authority  # noqa: PLW0603 - one native authority per process.
    _authority = authority
    driver = get_driver()
    driver.config.__dict__["superusers"] = _ScopedSuperusers()
    _install_matcher_scopes()

    async def check(self: SuperUser, bot: Bot, event: Event) -> bool:
        """Check the event's physical sender in its exact platform namespace."""
        del self
        try:
            subject = event.get_user_id()
            route = physical_route(bot, event)
            native = route.bot if route is not None else bot
            platform = platform_for_adapter(
                native.type, getattr(native, "platform", None)
            )
            return _authority is not None and _authority.allows(
                PlatformIdentity(platform, subject)
            )
        except AttributeError, ValueError:
            return False

    SuperUser.__call__ = check
