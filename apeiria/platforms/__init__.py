"""Expose platform identity and neutral values."""

from apeiria.platforms.identity import (
    PlatformIdentity,
    adapter_namespace,
    is_registered_platform,
    platform_for_adapter,
    supports_adapter,
)
from apeiria.platforms.values import (
    ActorRef,
    MessageAnchor,
    Outcome,
    PlatformKey,
    ReactionSpec,
    SceneKind,
    SceneRef,
)

__all__ = [
    "ActorRef",
    "MessageAnchor",
    "Outcome",
    "PlatformIdentity",
    "PlatformKey",
    "ReactionSpec",
    "SceneKind",
    "SceneRef",
    "adapter_namespace",
    "is_registered_platform",
    "platform_for_adapter",
    "supports_adapter",
]
