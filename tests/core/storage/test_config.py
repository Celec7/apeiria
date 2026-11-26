"""Verify configuration, database, backup and restore boundaries."""

from pathlib import Path

import pytest
from nonebot.config import Config as NativeConfig
from pydantic import BaseModel, Field

from apeiria import config
from apeiria.extension_entries import Entry


def test_config_roundtrip_revision_and_redaction(tmp_path: Path) -> None:
    """Persist structured changes atomically and redact invalid secret values."""
    path = tmp_path / "config.yaml"
    draft = config.initialize(path)
    config.put_extension(
        draft.config,
        "plugins",
        "example",
        Entry(config={"nested": {"key": "value"}}),
        owner="example-package",
    )
    saved = config.save(draft.config, path, expected_revision=draft.revision)
    records = config.extension_records(saved.config, "plugins")
    assert records["example"][1].config["nested"] == {"key": "value"}
    with pytest.raises(config.ConfigConflictError):
        config.save(config.Config(), path, expected_revision=draft.revision)
    assert config.load(path) == saved

    class Plugin(BaseModel):
        count: int = Field(ge=1)

    settings = config.Config()
    config.put_extension(
        settings,
        "plugins",
        "example",
        Entry(config={"count": "secret-bad-value"}),
        owner="example-package",
    )
    models = {("nonebot", "nonebot"): NativeConfig, ("plugins", "example"): Plugin}
    with pytest.raises(config.ConfigError) as error:
        config.validate(settings, models)
    assert "count" in str(error.value)
    assert "secret-bad-value" not in str(error.value)


def test_config_save_is_atomic(tmp_path: Path) -> None:
    """Reject invalid source without replacing the previous committed bytes."""
    path = tmp_path / "config.yaml"
    original = config.initialize(path)
    before = path.read_bytes()
    with pytest.raises(config.ConfigError):
        config.save_source(
            "plugins: {example: {date: 2026-10-22}}",
            path,
            expected_revision=original.revision,
        )
    assert path.read_bytes() == before
    assert config.load(path) == original
