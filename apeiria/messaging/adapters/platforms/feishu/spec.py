"""Declare this platform AdapterSpec."""

# ruff: noqa: TID252

from apeiria.messaging.adapters.spec import ActionSpec, AdapterSpec
from apeiria.platforms.values import PlatformKey

from ..spec_helpers import (
    BASE_ANCHOR,
    PRIVATE_GROUP,
    build,
    markdown,
)


def spec(key: PlatformKey) -> AdapterSpec:
    """Build the platform support declaration."""
    return build(
        key,
        actions={
            "recall": ActionSpec(PRIVATE_GROUP, BASE_ANCHOR),
            "react": ActionSpec(PRIVATE_GROUP, BASE_ANCHOR),
        },
        content_overrides={"markdown": markdown("feishu_post_md")},
    )
