"""Verify management configuration, diagnostics, extensions, updates and restart."""

import pytest

from apeiria import config
from tests.support.update_execution import project as project
from tests.support.web import PASSWORD


async def test_extension_install_and_uninstall(monkeypatch, tmp_path, source) -> None:
    """Install a wheel, then remove its package and grouped configuration."""
    from apeiria.extensions.environment.environment import Environment
    from apeiria.extensions.install.install import install
    from apeiria.extensions.install.uninstall import uninstall
    from apeiria.extensions.inventory.inventory import packages
    from apeiria.extensions.types import WheelSource
    from tests.support.fake_uv import patch
    from tests.support.wheels import build_wheel_from_source

    patch(monkeypatch)
    (source / "fixture_plugin/__init__.py").write_text(
        "from nonebot.plugin import PluginMetadata\n"
        '__plugin_meta__ = PluginMetadata(name="Fixture", description="", usage="")\n'
        "VALUE = 1\n"
    )
    wheel = build_wheel_from_source(source, tmp_path / "dist")
    config.initialize(tmp_path / "data/config.yaml")
    environment = Environment(tmp_path)
    await environment.initialize()
    installed = await install(tmp_path, WheelSource(path=str(wheel)))
    assert installed.package.name == "fixture-plugin"
    assert any(item.name == "fixture-plugin" for item in packages(environment))

    result = await uninstall(tmp_path, "fixture-plugin")
    assert result.package_removed
    assert not result.config_kept
    assert [item.module for item in result.config_removed] == ["fixture_plugin"]
    snapshot = config.load(tmp_path / "data/config.yaml")
    assert "fixture_plugin" not in config.extension_records(snapshot.config, "plugins")
    assert not any(item.name == "fixture-plugin" for item in packages(environment))


async def _wait_job(client, identity: str) -> dict:
    """Poll one owned extension job until it settles."""
    import asyncio

    async with asyncio.timeout(10):
        while True:
            response = await client.get(f"/api/extensions/jobs/{identity}")
            response.raise_for_status()
            job = response.json()
            if job["status"] != "running":
                return job
            await asyncio.sleep(0.01)


async def test_extension_install_job_and_unknown_result(
    client, tmp_path, source, monkeypatch
) -> None:
    """Complete an HTTP install job and keep an unknown job distinct."""
    from apeiria.extensions.environment.environment import Environment
    from tests.support.fake_uv import patch
    from tests.support.wheels import build_wheel_from_source

    patch(monkeypatch)
    await client.post(
        "/api/auth/login", json={"username": "admin", "password": PASSWORD}
    )
    config.initialize(tmp_path / "data/config.yaml")
    await Environment(tmp_path).initialize()
    (source / "fixture_plugin/__init__.py").write_text(
        "from nonebot.plugin import PluginMetadata\n"
        '__plugin_meta__ = PluginMetadata(name="Fixture", description="", usage="")\n'
        "VALUE = 1\n"
    )
    wheel = build_wheel_from_source(source, tmp_path / "dist")
    response = await client.post(
        "/api/extensions/install",
        json={"kind": "plugin", "source": {"kind": "wheel", "path": str(wheel)}},
    )
    assert response.status_code == 202, response.text
    job = await _wait_job(client, response.json()["id"])
    assert job["status"] == "succeeded"
    assert job["result"]["package"]["name"] == "fixture-plugin"
    assert job["result"]["entries"][0]["enabled"] is True
    state = (await client.get("/api/extensions/plugins")).json()
    assert any(item["name"] == "fixture-plugin" for item in state)
    assert (await client.get("/api/extensions/jobs/missing")).status_code == 404


async def test_extension_sync_restores_files_after_failure(
    tmp_path, monkeypatch
) -> None:
    """Restore manifest and lock when the relock process fails."""
    from apeiria.extensions import ExtensionError
    from apeiria.extensions.environment import project as project_ops
    from apeiria.extensions.environment.environment import Environment

    environment = Environment(tmp_path)
    environment.path.mkdir(parents=True, exist_ok=True)
    environment.manifest.write_text(
        '[project]\nname = "apeiria-extensions"\nversion = "0.0.0"\n'
        'requires-python = ">=3.14"\ndependencies = ["demo-pkg"]\n\n'
        "[tool.uv]\npackage = false\n"
        'constraint-dependencies = ["nonebot2==0.0.1"]\n\n'
        "[tool.uv.sources]\n"
        'demo-pkg = { path = "/tmp/demo", editable = true }\n'
    )
    environment.lockfile.write_text("version = 1\n")
    before_manifest = environment.manifest.read_bytes()
    before_lock = environment.lockfile.read_bytes()

    async def fail(*_args: object, **_kwargs: object) -> tuple[str, str]:
        reason = "lock failed"
        raise ExtensionError(reason)

    monkeypatch.setattr(
        "apeiria.extensions.environment.environment.shared_versions",
        lambda: {"nonebot2": "9.9.9"},
    )
    monkeypatch.setattr(project_ops, "uv", fail)
    with pytest.raises(ExtensionError, match="lock failed"):
        await environment.sync()
    assert environment.manifest.read_bytes() == before_manifest
    assert environment.lockfile.read_bytes() == before_lock
    assert not (environment.path / ".sync-rollback").exists()


async def test_extension_install_failure_keeps_package_visible(
    tmp_path, source, monkeypatch
) -> None:
    """Keep the installed package visible when entry configuration is unavailable."""
    from apeiria.extensions.environment.environment import Environment
    from apeiria.extensions.install.install import install
    from apeiria.extensions.types import WheelSource
    from tests.support.fake_uv import patch
    from tests.support.wheels import build_wheel_from_source

    patch(monkeypatch)
    (source / "fixture_plugin/__init__.py").write_text(
        "from nonebot.plugin import PluginMetadata\n"
        '__plugin_meta__ = PluginMetadata(name="Fixture", description="", usage="")\n'
        "VALUE = 1\n"
    )
    wheel = build_wheel_from_source(source, tmp_path / "dist")
    await Environment(tmp_path).initialize()
    result = await install(tmp_path, WheelSource(path=str(wheel)))
    assert result.package.name == "fixture-plugin"
    assert result.stages.environment.status == "succeeded"
    assert result.stages.entries.status == "failed"
    assert result.stages.config.status == "skipped"
    assert result.entries[0].enabled is False
