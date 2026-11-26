"""Check protected runtime paths and source mutations before an update."""

import os
from pathlib import Path

from apeiria import config
from apeiria.db import resources as database_resources
from apeiria.updates.types import Snapshot, UpdateError

from .git import PROTECTED, overlap


def protected(root: Path, resources: tuple[Path, ...]) -> tuple[str, ...]:
    """Include runtime directories and every configured SQLite sidecar path."""
    protected_paths = list(PROTECTED)
    databases = list(resources)
    source = root / "data/config.yaml"
    if source.exists():
        try:
            database = root / config.load(source).config.apeiria.database
        except config.ConfigError as exc:
            reason = "当前配置无效，无法确认数据库保护路径，请先修复配置"
            raise UpdateError(reason) from exc
        databases.append(database)
    for resource in databases:
        database = root / resource
        for path in (
            Path(os.path.abspath(database)),  # noqa: PTH100 - keep lexical alias.
            database.resolve(),
        ):
            protected_paths.extend(
                resource.relative_to(root).as_posix()
                for resource in database_resources(path)
                if resource.is_relative_to(root)
            )
    return tuple(dict.fromkeys(protected_paths))


def dirty(snapshot: Snapshot, protected_paths: tuple[str, ...]) -> bool:
    """Ignore untracked runtime resources when checking owned source mutations."""
    return any(
        not any(overlap(change.path, name) for name in protected_paths)
        for change in snapshot.changes
    )
