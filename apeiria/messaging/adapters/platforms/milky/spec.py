"""Declare this platform AdapterSpec."""

# ruff: noqa: TID252

from apeiria.messaging.adapters.spec import ActionSpec, AdapterSpec, ContentSpec
from apeiria.platforms.values import PlatformKey

from ..spec_helpers import (
    BASE_ANCHOR,
    BASE_DELTA,
    BASE_TARGET,
    GROUP,
    PRIVATE_GROUP,
    build,
)


def spec(key: PlatformKey) -> AdapterSpec:
    """Build the platform support declaration."""
    return build(
        key,
        actions={
            "recall": ActionSpec(PRIVATE_GROUP, BASE_ANCHOR),
            "poke": ActionSpec(PRIVATE_GROUP, BASE_DELTA),
            "react": ActionSpec(GROUP, {"anchor": "delta"}),
        },
        content_overrides={"mention_all": ContentSpec(GROUP, BASE_TARGET)},
    )
