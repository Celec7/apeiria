"""Build AdapterSpec declarations from shared Base defaults."""

from collections.abc import Mapping

from apeiria.messaging.adapters.spec import (
    ActionKind,
    ActionSpec,
    AdapterSpec,
    ContentKind,
    ContentSpec,
    Implementation,
    MarkdownDialect,
    SupportContext,
)
from apeiria.platforms.values import PlatformKey, SceneKind

ALL_SCENES: frozenset[SceneKind] = frozenset({"private", "group", "guild", "channel"})
PRIVATE_GROUP: frozenset[SceneKind] = frozenset({"private", "group"})
GROUP: frozenset[SceneKind] = frozenset({"group"})
CHANNEL: frozenset[SceneKind] = frozenset({"channel"})
BASE_TARGET: Mapping[SupportContext, Implementation] = {"target": "base"}
BASE_ANCHOR: Mapping[SupportContext, Implementation] = {"anchor": "base"}
BASE_EVENT: Mapping[SupportContext, Implementation] = {
    "event": "base",
    "receipt": "base",
    "anchor": "delta",
}
BASE_DELTA: Mapping[SupportContext, Implementation] = {"target": "delta"}


def action(scenes: frozenset[SceneKind] = ALL_SCENES) -> ActionSpec:
    """Build one target-scoped Base action."""
    return ActionSpec(scenes, BASE_TARGET)


def markdown(
    dialect: MarkdownDialect, scenes: frozenset[SceneKind] = ALL_SCENES
) -> ContentSpec:
    """Declare one Delta-owned Markdown dialect."""
    return ContentSpec(scenes, BASE_DELTA, dialect=dialect)


def build(
    key: PlatformKey,
    *,
    actions: Mapping[ActionKind, ActionSpec] | None = None,
    content_overrides: Mapping[ContentKind, ContentSpec] | None = None,
) -> AdapterSpec:
    """Combine shared Base declarations with platform overrides."""
    declared_actions: dict[ActionKind, ActionSpec] = {"send": action()}
    declared_content: dict[ContentKind, ContentSpec] = {}
    if actions:
        declared_actions.update(actions)
    if content_overrides:
        declared_content.update(content_overrides)
    return AdapterSpec(key, declared_actions, declared_content)


__all__ = [
    "ALL_SCENES",
    "BASE_ANCHOR",
    "BASE_DELTA",
    "BASE_EVENT",
    "BASE_TARGET",
    "CHANNEL",
    "GROUP",
    "PRIVATE_GROUP",
    "action",
    "build",
    "markdown",
]
