"""Declare this platform AdapterSpec."""

# ruff: noqa: TID252

from apeiria.messaging.adapters.spec import ActionSpec, AdapterSpec
from apeiria.platforms.values import PlatformKey

from ..spec_helpers import (
    BASE_EVENT,
    CHANNEL,
    build,
    markdown,
)


def spec(key: PlatformKey) -> AdapterSpec:
    """Build the platform support declaration."""
    return build(
        key,
        actions={
            "recall": ActionSpec(
                frozenset({"private", "group", "channel"}), BASE_EVENT
            ),
            "react": ActionSpec(CHANNEL, BASE_EVENT),
        },
        content_overrides={"markdown": markdown("qq_markdown")},
    )
