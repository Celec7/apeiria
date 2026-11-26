"""Build package-owned configuration fixtures for application tests."""

from pathlib import Path
from typing import Any

from apeiria import config
from apeiria.extension_entries import Entry, Policy
from apeiria.extensions.inventory.modules import configuration_owner


def set_extension_config(
    snapshot: config.Snapshot,
    root: Path,
    target: config.Target,
    values: dict[str, Any],
    *,
    load: Policy = "enabled",
) -> None:
    """Store one extension's native options and policy in its proven group."""
    module = target.module
    if module is None:
        raise ValueError
    owner = configuration_owner(root, module)
    config.put_extension(
        snapshot.config,
        target.section,
        target.module,
        Entry(load=load, config=values),
        owner=owner,
    )
