"""Persist focused superuser changes through the canonical YAML source."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

from apeiria import config
from apeiria.platforms import PlatformIdentity


@dataclass(frozen=True)
class GrantSnapshot:
    """Describe persisted superuser grants and their source revision."""

    identities: tuple[str, ...]
    revision: str


def read(path: Path) -> GrantSnapshot:
    """Read canonical grants without changing the configuration source."""
    snapshot = config.load(path)
    identities = tuple(sorted(set(snapshot.config.nonebot.get("superusers", ()))))
    return GrantSnapshot(identities=identities, revision=snapshot.revision)


def change(
    path: Path,
    identity: str,
    operation: Literal["grant", "revoke"],
    *,
    expected_revision: str,
) -> GrantSnapshot:
    """Change one exact principal while preserving every other YAML value.

    Args:
        path: Canonical application configuration path.
        identity: Fully qualified physical identity.
        operation: Whether to add or remove the exact principal.
        expected_revision: SHA-256 revision observed by the administrator.

    Returns:
        The committed grant set and new configuration revision.

    Raises:
        config.ConfigConflictError: If the source changed since it was read.
        config.ConfigError: If the source or principal is invalid.
    """
    try:
        principal = str(PlatformIdentity.parse_registered(identity))
    except ValueError as exc:
        raise config.ConfigError("超级用户必须使用已知平台的完整身份") from exc
    if operation not in {"grant", "revoke"}:
        raise config.ConfigError("超级用户变更操作无效")
    source = config.read(path)
    if source.revision != expected_revision:
        raise config.ConfigConflictError("配置已被修改，请重新读取后再提交")
    settings = config.parse(source.text)
    current = set(settings.nonebot.get("superusers", ()))
    if operation == "grant":
        current.add(principal)
    else:
        current.discard(principal)
    values = yaml.safe_load(source.text)
    nonebot_values = values.setdefault("nonebot", {})
    nonebot_values["superusers"] = sorted(current)
    text = yaml.safe_dump(values, allow_unicode=True, sort_keys=False)
    saved = config.save_source(text, path, expected_revision=expected_revision)
    return GrantSnapshot(identities=tuple(sorted(current)), revision=saved.revision)
