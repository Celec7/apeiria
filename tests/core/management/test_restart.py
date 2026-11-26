"""Verify management configuration, diagnostics, extensions, updates and restart."""

import pytest

from tests.support.update_execution import project as project
from tests.support.web import PASSWORD


def test_restart_runs_pre_exec_after_shutdown_and_fails_closed(monkeypatch) -> None:
    """Replace only after shutdown and never exec when the handoff fails."""
    import os
    import signal

    from apeiria.restart import Restart, RunError

    events = []
    restart = Restart(managed=True)
    monkeypatch.setattr(signal, "getsignal", lambda _: object())
    monkeypatch.setattr(os, "kill", lambda *_: events.append("shutdown"))
    monkeypatch.setattr(os, "execv", lambda *_: events.append("exec"))

    async def prepare() -> None:
        events.append("prepare")

    restart.register_pre_exec(prepare)
    restart.request()
    restart.closed = True
    restart.finish()
    assert events == ["shutdown", "prepare", "exec"]

    events.clear()
    failed = Restart(managed=True)

    async def fail() -> None:
        events.append("prepare")
        raise RuntimeError

    failed.register_pre_exec(fail)
    failed.request()
    failed.closed = True
    with pytest.raises(RunError, match="exec") as error:
        failed.finish()
    assert isinstance(error.value.__cause__, RuntimeError)
    assert events == ["shutdown", "prepare"]


@pytest.mark.slow
def test_restart_waits_for_install_and_replaces_exactly_once(  # noqa: PLR0915
    short_instance, source, monkeypatch, native_server
) -> None:
    """Wait for an admitted install, then replace the process and notify once."""
    import asyncio
    import shutil
    import sys
    import time

    import httpx

    from apeiria.extensions.environment.environment import Environment

    root = short_instance.root
    environment = Environment(root)
    asyncio.run(environment.initialize())
    uv = shutil.which("uv")
    assert uv
    binary = root / "bin/uv"
    binary.parent.mkdir()
    ready = root / "install-ready"
    closing = root / "closing"
    release = root / "release"
    events = root / "events.log"
    binary.write_text(f"""#!{sys.executable}
import os,sys,time
from pathlib import Path
if sys.argv[1] == "sync" and "--dry-run" not in sys.argv:
    Path({str(ready)!r}).touch()
    while not Path({str(release)!r}).exists(): time.sleep(0.01)
os.execv({uv!r}, [{uv!r}, *sys.argv[1:]])
""")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(binary.parent))
    setup = f"""
from pathlib import Path
jobs = driver.server_app.state.runtime.jobs
original_close = jobs.close
async def close_jobs():
    Path({str(closing)!r}).touch()
    await original_close()
jobs.close = close_jobs
restart = driver.server_app.state.runtime.restart
async def prepare_restart():
    "Record that shutdown completed and the pre-exec phase began."
    with Path({str(events)!r}).open("a") as stream: stream.write("prepare\\n")
restart.register_pre_exec(prepare_restart)
@driver.on_startup
async def mark_started():
    with Path({str(events)!r}).open("a") as stream: stream.write("start\\n")
@driver.on_shutdown
async def mark_closed():
    with Path({str(events)!r}).open("a") as stream: stream.write("closed\\n")
"""
    with (
        native_server(root, setup=setup, managed=True) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        assert (
            client.post("/api/restart", json={"instance_id": "0" * 32}).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login",
                json={"username": "admin", "password": PASSWORD},
            ).status_code
            == 200
        )
        initial = client.get("/api/status").json()
        assert not initial["restart_required"]
        install = client.post(
            "/api/extensions/install",
            json={
                "kind": "plugin",
                "source": {"kind": "local", "path": str(source)},
            },
        )
        assert install.status_code == 202, install.text
        job = install.json()["id"]
        deadline = time.monotonic() + 60
        while not ready.exists() and time.monotonic() < deadline:
            state = client.get(f"/api/extensions/jobs/{job}").json()
            if state["status"] == "failed":
                pytest.fail(f"install job failed: {state.get('error')}")
            time.sleep(0.01)
        assert ready.exists()
        assert client.get("/api/status").json()["restart_required"]
        response = client.post(
            "/api/restart", json={"instance_id": initial["instance_id"]}
        )
        assert response.status_code == 202, response.text
        try:
            deadline = time.monotonic() + 60
            while not closing.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert closing.exists()
            assert events.read_text().splitlines() == ["start"]
        finally:
            release.touch()
        deadline = time.monotonic() + 60
        while True:
            assert time.monotonic() < deadline
            try:
                response = client.get("/api/status", timeout=1)
                current = response.json() if response.status_code == 200 else None
            except httpx.TransportError:
                current = None
            if current and current["instance_id"] != initial["instance_id"]:
                break
            time.sleep(0.01)
        assert not current["restart_required"]
        assert not current["restart_requested"]
        assert client.get("/api/auth/session").status_code == 200
        assert events.read_text().splitlines() == [
            "start",
            "closed",
            "prepare",
            "start",
        ]
