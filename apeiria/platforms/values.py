"""Define platform-neutral identity, scene and action values."""

from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote, unquote

type SceneKind = Literal["private", "group", "guild", "channel"]
type Outcome = Literal["done", "failed", "unknown"]


@dataclass(frozen=True, slots=True)
class PlatformKey:
    """Identify a protocol family and its optional underlying platforms.

    Args:
        family: Canonical protocol namespace, such as ``qq`` or ``onebot.v11``.
        providers: Underlying platforms for carrier adapters such as Satori.
    """

    family: str
    providers: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """Validate the family and normalize provider storage."""
        if not self.family:
            raise ValueError
        object.__setattr__(self, "providers", frozenset(self.providers))
        if any(not provider for provider in self.providers):
            raise ValueError

    @classmethod
    def parse(cls, value: str) -> PlatformKey:
        """Parse one canonical platform namespace without inferring aliases.

        Args:
            value: Platform namespace such as ``qq`` or ``satori.discord+telegram``.

        Returns:
            The parsed key.

        Raises:
            ValueError: If the namespace is empty or malformed.
        """
        if not value:
            raise ValueError
        family = value
        rest = ""
        for candidate in ("onebot.v12", "satori"):
            if value == candidate:
                return cls(candidate)
            if value.startswith(candidate + "."):
                family = candidate
                rest = value[len(candidate) + 1 :]
                break
        if not rest:
            return cls(family)
        providers = frozenset(
            unquote(provider) for provider in rest.split("+") if provider
        )
        if not providers or any(not provider for provider in providers):
            raise ValueError
        return cls(family, providers)

    def __str__(self) -> str:
        """Return the canonical namespace used by channel identities."""
        if not self.providers:
            return self.family
        providers = "+".join(
            quote(provider, safe="") for provider in sorted(self.providers)
        )
        return f"{self.family}.{providers}"


@dataclass(frozen=True, slots=True)
class SceneRef:
    """Identify a conversation scene independently of a native event."""

    kind: SceneKind
    id: str
    parent: str = ""

    def __post_init__(self) -> None:
        """Reject scenes without a physical destination."""
        if not self.id:
            raise ValueError


@dataclass(frozen=True, slots=True)
class ActorRef:
    """Identify a user or bot within one operation context."""

    id: str
    kind: Literal["user", "bot"] = "user"

    def __post_init__(self) -> None:
        """Reject actors without a physical identity."""
        if not self.id:
            raise ValueError


@dataclass(frozen=True, slots=True)
class MessageAnchor:
    """Point at one platform message without retaining a native SDK object.

    Args:
        external_id: Platform message identity.
        scene: Conversation that owns the message.
        reply_token: Platform quote token such as QQ REFIDX.
        sequence: Platform message sequence such as Milky ``message_seq``.
    """

    external_id: str
    scene: SceneRef
    reply_token: str | None = None
    sequence: int | None = None

    def __post_init__(self) -> None:
        """Reject incomplete anchors and impossible sequence values."""
        if not self.external_id:
            raise ValueError
        if self.sequence is not None and self.sequence < 0:
            raise ValueError


@dataclass(frozen=True, slots=True)
class ReactionSpec:
    """Select one native reaction change independently of SDK classes."""

    namespace: str
    value: str
    remove: bool = False

    def __post_init__(self) -> None:
        """Reject empty reaction namespaces and values."""
        if not self.namespace or not self.value:
            raise ValueError


__all__ = [
    "ActorRef",
    "MessageAnchor",
    "Outcome",
    "PlatformKey",
    "ReactionSpec",
    "SceneKind",
    "SceneRef",
]
