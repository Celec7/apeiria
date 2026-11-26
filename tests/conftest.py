"""Own native HTTP server subprocesses and their atomically allocated listeners."""

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from tempfile import TemporaryFile

import pytest


@pytest.fixture(autouse=True)
def isolate_plugin_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep native plugin imports and subprocesses out of the user's LocalStore."""
    monkeypatch.setenv("LOCALSTORE_DATA_DIR", str(tmp_path / "data/plugin-data"))


@pytest.fixture(autouse=True)
def isolate_tool_declarations() -> None:
    """Prevent process-local public declarations from leaking across tests."""
    from tests.support.declarations import clear

    clear()
    yield
    clear()


FAKE_ENVIRONMENT_MODULES = frozenset(
    {
        "tests.test_extension_api",
        "tests.test_extension_cli_new",
        "tests.test_extension_entries",
        "tests.test_extension_install",
    }
)


@pytest.fixture(autouse=True)
def fake_extension_environment(request, monkeypatch) -> None:
    """Keep wheel-only extension logic tests off the real uv process."""
    if request.module.__name__ not in FAKE_ENVIRONMENT_MODULES:
        return
    from tests.support.fake_uv import patch

    patch(monkeypatch)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Classify tests by the fixtures that determine their runtime cost."""
    for item in items:
        fixtures = set(item.fixturenames)
        if "native_server" in fixtures:
            item.add_marker(pytest.mark.e2e)
            item.add_marker(pytest.mark.slow)
        elif fixtures & {"app", "client"}:
            item.add_marker(pytest.mark.integration)


def pytest_collection_finish(session: pytest.Session) -> None:
    """Ensure Uninfo is registered, including suites that already require it."""
    del session
    import nonebot

    nonebot.require("nonebot_plugin_uninfo")


@contextmanager
def _server(
    root: Path,
    *,
    setup: str = "",
    shutdown_timeout: float = 10,
    shutdown: Callable[[], None] | None = None,
    managed: bool = False,
    python: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Iterator[str]:
    """Run one native server with retained output and guaranteed process cleanup.

    Interpreter and project selection variables are removed from the inherited
    environment so tests control the extension environment; ``env`` overrides win.
    """
    entry = (
        """
import sys
from pathlib import Path
import apeiria.app as application
from nonebot.drivers.fastapi import Driver
configure = application.configure
run_driver = Driver.run
def assemble(*args, **kwargs):
    global driver
    driver = configure(*args, **kwargs)
    exec(sys.argv[3], globals())
    return driver
def serve(self, *args, **kwargs):
    return run_driver(self, *args, fd=int(sys.argv[2]), **kwargs)
application.configure = assemble
Driver.run = serve
application.run(Path(sys.argv[1]))
"""
        if managed
        else "import sys; from pathlib import Path; "
        "from apeiria.app import configure; "
        "driver = configure(Path(sys.argv[1])); "
        "exec(sys.argv[3]); driver.run(fd=int(sys.argv[2]))"
    )
    with socket.socket() as listener, TemporaryFile() as output_file:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        environment = os.environ.copy()
        for key in (
            "VIRTUAL_ENV",
            "UV_MANAGED_PYTHON",
            "UV_PROJECT",
            "UV_PROJECT_ENVIRONMENT",
            "UV_PYTHON",
            "UV_PYTHON_DOWNLOADS",
            "UV_PYTHON_PREFERENCE",
            "UV_WORKING_DIR",
        ):
            environment.pop(key, None)
        environment["LOCALSTORE_DATA_DIR"] = str(root / "data/plugin-data")
        environment.update(env or {})
        process = subprocess.Popen(
            [
                str(python) if python is not None else sys.executable,
                "-c",
                entry,
                str(root),
                str(listener.fileno()),
                setup,
            ],
            pass_fds=(listener.fileno(),),
            stdout=output_file,
            stderr=subprocess.STDOUT,
            cwd=root if python is not None else None,
            env=environment,
        )
        output = b""
        ready = False
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                # Positional reads leave the child's shared write offset untouched.
                output += os.pread(output_file.fileno(), 65536, len(output))
                if b"Uvicorn running on" in output:
                    ready = True
                    break
                if process.poll() is not None:
                    output_file.seek(0)
                    output = output_file.read()
                    break
                time.sleep(0.02)
            assert ready, output.decode(errors="replace")
            yield address
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            try:
                try:
                    if shutdown is not None:
                        shutdown()
                finally:
                    process.wait(timeout=shutdown_timeout)
            except subprocess.TimeoutExpired:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                raise
            output_file.seek(0)
            output = output_file.read()
            if ready:
                assert process.returncode in (0, -signal.SIGTERM), output.decode(
                    errors="replace"
                )


@pytest.fixture
def native_server() -> Callable[..., AbstractContextManager[str]]:
    return _server


@pytest.fixture
def source(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("UV_OFFLINE", "1")
    directory = tmp_path / "external"
    directory.mkdir()
    (directory / "pyproject.toml").write_text("""
[project]
name = "fixture-plugin"
version = "0.1.0"
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
[tool.hatch.build.targets.wheel]
packages = ["fixture_plugin"]
""")
    (directory / "fixture_plugin").mkdir()
    (directory / "fixture_plugin/__init__.py").write_text("VALUE = 1\n")
    return directory
