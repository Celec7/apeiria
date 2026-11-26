"""Declare this platform AdapterSpec."""

# ruff: noqa: TID252

from apeiria.messaging.adapters.spec import ActionSpec, AdapterSpec
from apeiria.platforms.values import PlatformKey

from ..spec_helpers import (
    ALL_SCENES,
    BASE_DELTA,
    BASE_EVENT,
    CHANNEL,
    build,
)


def spec(key: PlatformKey) -> AdapterSpec:
    """Build the platform support declaration."""
    return build(
        key,
        actions={
            "send": ActionSpec(ALL_SCENES, BASE_DELTA),
            "recall": ActionSpec(ALL_SCENES, BASE_EVENT),
            "react": ActionSpec(CHANNEL, BASE_EVENT),
        },
    )
