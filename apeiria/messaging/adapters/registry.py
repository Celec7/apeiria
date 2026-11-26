"""Resolve bots to platform declarations, actions and narrow boundary facets."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING, Any, Protocol

from apeiria.messaging.adapters.contracts import PlatformActions
from apeiria.messaging.adapters.platforms import actions_for, package_for, spec_for
from apeiria.messaging.adapters.spec import AdapterSpec
from apeiria.platforms.identity import adapter_namespace, platform_for_adapter
from apeiria.platforms.values import ActorRef, Outcome, PlatformKey

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event


class AdapterIdentity(Protocol):
    """Expose the adapter display name used before importing platform modules."""

    @property
    def type(self) -> str:
        """Return the native NoneBot adapter display name."""
        ...


def message_id_fallback(bot: Bot, event: Event) -> str | None:
    """Read a message identity through UniSeg when no platform override exists."""
    from nonebot_plugin_alconna.uniseg.adapters import alter_get_exporter

    exporter = alter_get_exporter(bot.type)
    if exporter is None:
        return None
    try:
        return exporter.get_message_id(event)
    except NotImplementedError:
        return None


def platform_key(bot: AdapterIdentity) -> PlatformKey:
    """Resolve one Bot's canonical platform key without guessing aliases.

    Args:
        bot: Native NoneBot Bot or a test double exposing ``type``/``platform``.

    Returns:
        The canonical platform key, including carrier providers when exposed.
    """
    native = getattr(bot, "platform", None)
    provider = native if isinstance(native, str) else None
    adapter = getattr(bot, "type", None)
    if not isinstance(adapter, str):
        return PlatformKey("unknown")
    if adapter == "OneBot V12" and provider is not None:
        return PlatformKey("onebot.v12", frozenset({provider}))
    try:
        namespace = platform_for_adapter(adapter, provider)
    except ValueError:
        namespace = adapter_namespace(adapter)
    return PlatformKey.parse(namespace)


@dataclass(frozen=True, slots=True)
class _Facet:
    """Dispatch one consumer role to its platform module."""

    module: ModuleType | str

    def _module(self) -> ModuleType:
        module = self.module
        if isinstance(module, str):
            module = importlib.import_module(module)
            object.__setattr__(self, "module", module)
        return module

    def _function(self, name: str) -> Callable[..., Any]:
        """Locate one native function without importing an unselected adapter."""
        function = getattr(self._module(), name, None)
        if function is None:
            raise LookupError(name)
        return function

    def supports(self, name: str) -> bool:
        """Return whether this role exposes one native operation."""
        return hasattr(self._module(), name)


@dataclass(frozen=True, slots=True)
class ObservationOps(_Facet):
    """Translate native events and confirmations into Messaging values."""

    def details(self, bot: Bot, event: Event) -> Any:
        """Project native event details through the selected module."""
        return self._function("details")(bot, event)

    async def confirm(
        self,
        bot: Bot,
        api: str,
        data: dict[str, Any],
        result: Any,
        *,
        catalog: Any,
    ) -> Any:
        """Observe one confirmed native send."""
        return await self._function("confirm")(bot, api, data, result, catalog=catalog)

    async def incoming_recall(self, bot: Bot, event: Event, reader: Any) -> Any:
        """Observe one native deletion notice."""
        return await self._function("incoming_recall")(bot, event, reader)

    async def outgoing_recall(
        self,
        bot: Bot,
        api: str,
        data: dict[str, Any],
        result: Any,
        reader: Any,
    ) -> Any:
        """Observe one confirmed native deletion."""
        return await self._function("outgoing_recall")(bot, api, data, result, reader)

    def interaction_incoming(self, bot: Bot, event: Event) -> Any:
        """Observe native reaction or poke notices."""
        return self._function("interaction_incoming")(bot, event)

    def scene(self, bot: Bot, event: Event) -> Any:
        """Read one event scene without a native action."""
        return self._function("scene")(bot, event)

    async def enrich(self, bot: Bot, message: Any, profiles: Any) -> None:
        """Refresh presentation profiles without blocking message history."""
        await self._function("enrich")(bot, message, profiles)

    def event_session(self, bot: Bot, event: Event) -> bool:
        """Return whether the platform can read a session from event fields."""
        return bool(self._function("event_session")(bot, event))

    def message_id(self, bot: Bot, event: Event) -> str | None:
        """Read a native message identity, falling back to UniSeg projection."""
        module = self._module()
        function = getattr(module, "message_id", None)
        if (
            function is not None
            and getattr(function, "__module__", None) == module.__name__
        ):
            return function(bot, event)
        return message_id_fallback(bot, event)

    def reply_token(self, observations: Any) -> str | None:
        """Read a platform quote token from persisted observations."""
        return self._function("reply_token")(observations)


@dataclass(frozen=True, slots=True)
class RequestOps(_Facet):
    """Run one native request workflow for the requests plugin."""

    async def incoming(self, bot: Bot, event: Event) -> Any:
        """Read one native request notice."""
        return await self._function("request_incoming")(bot, event)

    async def verify(self, bot: Bot, request: Any) -> Any:
        """Verify one retained native request before a decision."""
        return await self._function("request_verify")(bot, request)

    async def apply(self, bot: Bot, request: Any, decision: Any) -> Any:
        """Apply one request decision through its native API."""
        return await self._function("request_apply")(bot, request, decision)

    async def notify(self, bot: Bot, target: str, text: str) -> Any:
        """Send one request notice through the native adapter."""
        return await self._function("request_notify")(bot, target, text)

    def reply(self, event: Event) -> Any:
        """Read one native request-command reply identity."""
        return self._function("request_reply")(event)

    def source(self, bot: Bot, event: Event) -> Any:
        """Read one native request-command source identity."""
        return self._function("request_source")(bot, event)


@dataclass(frozen=True, slots=True)
class RevokeOps(_Facet):
    """Verify and identify native messages for the revoke plugin."""

    async def target(self, bot: Bot, event: Event) -> Any:
        """Verify and return the quoted message targeted by revoke."""
        return await self._function("revoke_target")(bot, event)

    def trigger(self, bot: Bot, event: Event) -> Any:
        """Read the command message identity for optional cleanup."""
        return self._function("revoke_trigger")(bot, event)


@dataclass(frozen=True, slots=True)
class InteractionOps(_Facet):
    """Prepare one native interaction target from persisted values."""

    def prepare_reaction(self, channel: Any, target: Any, request: Any) -> Any:
        """Return a platform-validated reaction plan when supported."""
        return self._function("prepare_reaction")(channel, target, request)


@dataclass(frozen=True, slots=True)
class GroupOps(_Facet):
    """Read and administer one platform group through native operations."""

    async def info(self, ctx: Any) -> Any:
        """Read optional current group metadata."""
        return await self._function("info")(ctx)

    async def bot_state(self, ctx: Any) -> Any:
        """Read the current Bot's group role and message policy."""
        return await self._function("bot_state")(ctx)

    async def mute(
        self, ctx: Any, member: ActorRef, duration_ms: int | None
    ) -> Outcome:
        """Mute one current group member."""
        return await self._function("mute")(ctx, member, duration_ms)

    async def unmute(self, ctx: Any, member: ActorRef) -> Outcome:
        """Remove one current group member's mute."""
        return await self._function("unmute")(ctx, member)

    async def blacklist(
        self, ctx: Any, member: ActorRef, *, remove: bool = False
    ) -> Outcome:
        """Add or remove one current group member from the blacklist."""
        return await self._function("blacklist")(ctx, member, remove=remove)

    async def remove_members(
        self,
        ctx: Any,
        members: tuple[ActorRef, ...],
        *,
        add_to_blacklist: bool = False,
    ) -> Outcome:
        """Remove members from one group with optional blacklist state."""
        return await self._function("remove_members")(
            ctx, members, add_to_blacklist=add_to_blacklist
        )


@dataclass(frozen=True, slots=True)
class Platform:
    """Bind one platform declaration to narrow consumer-facing facets."""

    spec: AdapterSpec
    actions: PlatformActions
    observation: ObservationOps
    requests: RequestOps | None = None
    revoke: RevokeOps | None = None
    interactions: InteractionOps | None = None
    group: GroupOps | None = None


type PlatformFactory = Callable[[PlatformKey], Platform]


class PlatformRegistry:
    """Resolve one canonical platform key through a single factory."""

    def __init__(self, factory: PlatformFactory) -> None:
        """Bind the factory that assembles one Platform."""
        self._factory = factory
        self._cache: dict[PlatformKey, Platform] = {}

    def resolve(self, bot: AdapterIdentity) -> Platform:
        """Resolve one Bot through its canonical family."""
        return self.for_key(platform_key(bot))

    def for_key(self, key: PlatformKey) -> Platform:
        """Resolve and retain one stateless platform bundle per key."""
        cached = self._cache.get(key)
        if cached is None:
            cached = self._factory(key)
            self._cache[key] = cached
        return cached


_REQUEST_FAMILIES = frozenset({"onebot.v11", "milky", "satori", "qq"})
_INTERACTION_FAMILIES = frozenset({"milky"})
_GROUP_FAMILIES = frozenset({"qq"})
_REVOKE_FAMILIES = frozenset(
    {"onebot.v11", "onebot.v12", "milky", "discord", "feishu", "qq", "satori"}
)


class _UnsupportedObservation(ObservationOps):
    """Return neutral observations for an Adapter without a platform package."""

    def __init__(self) -> None:
        """Bind an empty module so the shared facet contract stays intact."""
        super().__init__(ModuleType("apeiria.messaging.unsupported"))

    def supports(self, name: str) -> bool:
        """Expose no optional native observation path."""
        del name
        return False

    def details(self, *_args: Any, **_kwargs: Any) -> None:
        """Do not synthesize message details for an unsupported Adapter."""
        return

    async def confirm(self, *_args: Any, **_kwargs: Any) -> None:
        """Do not record an unverifiable send."""
        return

    async def incoming_recall(self, *_args: Any, **_kwargs: Any) -> tuple[object, ...]:
        """Do not infer a recall fact."""
        return ()

    async def outgoing_recall(self, *_args: Any, **_kwargs: Any) -> tuple[object, ...]:
        """Do not infer an outgoing recall fact."""
        return ()

    def interaction_incoming(self, *_args: Any, **_kwargs: Any) -> tuple[object, ...]:
        """Do not infer an interaction fact."""
        return ()

    def scene(self, *_args: Any, **_kwargs: Any) -> None:
        """Do not synthesize a scene."""
        return

    async def enrich(self, *_args: Any, **_kwargs: Any) -> None:
        """Skip presentation enrichment."""
        return

    def event_session(self, *_args: Any, **_kwargs: Any) -> bool:
        """Do not claim event-only session support."""
        return False

    def message_id(self, *_args: Any, **_kwargs: Any) -> None:
        """Do not claim a native message identity."""
        return

    def reply_token(self, *_args: Any, **_kwargs: Any) -> None:
        """Do not claim a persisted quote token."""
        return


def _default_factory(key: PlatformKey) -> Platform:
    """Build one platform with its actions and narrow native facets."""
    try:
        package = package_for(key.family)
    except LookupError:
        return Platform(spec_for(key), actions_for(key), _UnsupportedObservation())
    module = importlib.import_module(f"{__package__}.platforms.{package}.boundary")
    request = (
        RequestOps(f"{__package__}.platforms.{package}.requests")
        if key.family in _REQUEST_FAMILIES
        else None
    )
    revoke = (
        RevokeOps(f"{__package__}.platforms.{package}.revoke")
        if key.family in _REVOKE_FAMILIES
        else None
    )
    spec = spec_for(key)
    return Platform(
        spec,
        actions_for(key),
        ObservationOps(module),
        request,
        revoke,
        (
            InteractionOps(f"{__package__}.platforms.{package}.interactions")
            if key.family in _INTERACTION_FAMILIES
            else None
        ),
        (
            GroupOps(f"{__package__}.platforms.{package}.group")
            if key.family in _GROUP_FAMILIES
            else None
        ),
    )


default_registry = PlatformRegistry(_default_factory)


def actions_for_key(key: PlatformKey) -> PlatformActions:
    """Build the concrete native actions for one platform key."""
    return actions_for(key)


def actions_for_bot(bot: AdapterIdentity) -> PlatformActions:
    """Build the concrete Base/Delta actions for one Bot."""
    return actions_for_key(platform_key(bot))


__all__ = [
    "AdapterIdentity",
    "GroupOps",
    "InteractionOps",
    "ObservationOps",
    "Platform",
    "PlatformFactory",
    "PlatformRegistry",
    "RequestOps",
    "RevokeOps",
    "actions_for_bot",
    "actions_for_key",
    "default_registry",
    "message_id_fallback",
    "platform_key",
]
