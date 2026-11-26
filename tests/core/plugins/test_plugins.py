"""Verify shipped plugins load with native ownership and documented options."""

import subprocess
import sys

import pytest


@pytest.mark.e2e
@pytest.mark.slow
def test_builtin_plugins_load_and_register() -> None:
    """Load every builtin in a fresh interpreter and inspect its matchers."""
    script = """
import nonebot
from apeiria.config import schema
from apeiria.plugins import BUILTINS
nonebot.init()
for name in BUILTINS:
    plugin = nonebot.load_plugin(name)
    assert plugin is not None, name
    assert plugin.module.__file__.endswith("/__init__.py"), name
    assert plugin.metadata is not None, name
    assert plugin.matcher, name
    assert not plugin.sub_plugins, name
    for matcher in plugin.matcher:
        assert matcher.plugin is plugin, (name, matcher)
        assert matcher.module_name.startswith(name + "."), (name, matcher.module_name)
    model = plugin.metadata.config
    if model is not None:
        assert model.__module__ == name + ".config", name
        document = schema(model)
        assert all(
            value.get("description") for value in document["properties"].values()
        )
        for value in document["$defs"].values():
            assert all(
                item.get("description")
                for item in value.get("properties", {}).values()
            )
    assert nonebot.get_plugin_by_module_name(name) is plugin
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
