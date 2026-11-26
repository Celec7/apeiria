"""Declare platform support paths without a type-level capability registry."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from apeiria.platforms.values import PlatformKey, SceneKind

type ActionKind = Literal["send", "recall", "react", "poke"]
type ContentKind = Literal["markdown", "mention_all"]
type MarkdownDialect = Literal[
    "discord",
    "feishu_post_md",
    "qq_markdown",
]
type SupportContext = Literal["target", "anchor", "event", "receipt", "request"]
type Implementation = Literal["base", "delta"]

_CONTEXTS = frozenset({"target", "anchor", "event", "receipt", "request"})
_IMPLEMENTATIONS = frozenset({"base", "delta"})


@dataclass(frozen=True, slots=True)
class ActionSpec:
    """Describe one action's scenes and supported context paths."""

    scenes: frozenset[SceneKind]
    contexts: Mapping[SupportContext, Implementation]

    def __post_init__(self) -> None:
        """Freeze the declaration and reject inconsistent context metadata."""
        object.__setattr__(self, "scenes", frozenset(self.scenes))
        object.__setattr__(self, "contexts", MappingProxyType(dict(self.contexts)))
        if not set(self.contexts) <= _CONTEXTS:
            raise ValueError
        if not set(self.contexts.values()) <= _IMPLEMENTATIONS:
            raise ValueError

    def supports(self, scene: SceneKind, context: SupportContext) -> bool:
        """Return whether the action is declared for this scene and context."""
        return scene in self.scenes and context in self.contexts

    def implementation(
        self, scene: SceneKind, context: SupportContext
    ) -> Implementation | None:
        """Return the declared implementation for one scene and context."""
        if scene not in self.scenes:
            return None
        return self.contexts.get(context)


@dataclass(frozen=True, slots=True)
class ContentSpec:
    """Describe one content form's scenes and supported context paths."""

    scenes: frozenset[SceneKind]
    contexts: Mapping[SupportContext, Implementation]
    dialect: MarkdownDialect | None = None

    def __post_init__(self) -> None:
        """Freeze the declaration and reject unknown context values."""
        object.__setattr__(self, "scenes", frozenset(self.scenes))
        object.__setattr__(self, "contexts", MappingProxyType(dict(self.contexts)))
        if not set(self.contexts) <= _CONTEXTS:
            raise ValueError
        if not set(self.contexts.values()) <= _IMPLEMENTATIONS:
            raise ValueError

    def supports(self, scene: SceneKind, context: SupportContext) -> bool:
        """Return whether the content form is declared for this context."""
        return scene in self.scenes and context in self.contexts

    def implementation(
        self, scene: SceneKind, context: SupportContext
    ) -> Implementation | None:
        """Return the declared implementation for one scene and context."""
        if scene not in self.scenes:
            return None
        return self.contexts.get(context)


@dataclass(frozen=True, slots=True)
class AdapterSpec:
    """Declare one platform's action and content support paths."""

    platform: PlatformKey
    actions: Mapping[ActionKind, ActionSpec]
    content: Mapping[ContentKind, ContentSpec]

    def __post_init__(self) -> None:
        """Freeze nested declarations so runtime callers cannot mutate them."""
        object.__setattr__(self, "actions", MappingProxyType(dict(self.actions)))
        object.__setattr__(self, "content", MappingProxyType(dict(self.content)))

    def action(self, kind: ActionKind) -> ActionSpec | None:
        """Return one action declaration when present."""
        return self.actions.get(kind)

    def content_spec(self, kind: ContentKind) -> ContentSpec | None:
        """Return one content declaration when present."""
        return self.content.get(kind)

    def supports(
        self,
        action: ActionKind,
        scene: SceneKind,
        context: SupportContext,
    ) -> bool:
        """Return whether the platform declares this action path."""
        value = self.actions.get(action)
        return value is not None and value.supports(scene, context)

    def implementation(
        self,
        action: ActionKind,
        scene: SceneKind,
        context: SupportContext,
    ) -> Implementation | None:
        """Return the implementation for one action path."""
        value = self.actions.get(action)
        return value.implementation(scene, context) if value is not None else None


__all__ = [
    "ActionKind",
    "ActionSpec",
    "AdapterSpec",
    "ContentKind",
    "ContentSpec",
    "Implementation",
    "MarkdownDialect",
    "SupportContext",
]
