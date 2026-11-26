"""Provide isolated update execution projects and helpers for tests."""

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest


def git(root, *args: str) -> str:
    """Run one bounded Git command in an isolated test checkout."""
    result = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=root,
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )
    return result.stdout.strip()


def uv(root, *args: str) -> None:
    """Run uv offline against the fixture project."""
    result = subprocess.run(
        ["uv", *args, "--project", str(root), "--offline"],
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
def project(tmp_path) -> Path:
    """Create two commits with different installable dependency versions."""
    root = tmp_path / "application"
    root.mkdir()
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    for version in ("1.0.0", "2.0.0"):
        info = f"fixture_core-{version}.dist-info"
        with zipfile.ZipFile(
            wheels / f"fixture_core-{version}-py3-none-any.whl", "w"
        ) as wheel:
            wheel.writestr(
                info + "/METADATA",
                f"Metadata-Version: 2.1\nName: fixture-core\nVersion: {version}\n",
            )
            wheel.writestr(
                info + "/WHEEL",
                "Wheel-Version: 1.0\nGenerator: fixture\n"
                "Root-Is-Purelib: true\nTag: py3-none-any\n",
            )
            wheel.writestr(info + "/RECORD", "")
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.invalid")
    (root / ".gitignore").write_text(
        "data/\n.apeiria/\n.venv/\n*.private\n__pycache__/\n"
    )
    manifest = (
        '[project]\nname="fixture-app"\nversion="0.1.0"\nrequires-python=">=3.12"\n'
        'dependencies=["fixture-core==1.0.0"]\n[tool.uv]\npackage=false\nno-index=true\n'
        f"find-links=[{json.dumps(str(wheels))}]\n"
    )
    (root / "pyproject.toml").write_text(manifest)
    (root / "app.py").write_text("original\n")
    (root / "version.py").write_text("VALUE=1\n")
    (root / "notes.txt").write_text("original notes\n")
    uv(root, "lock", "--python", sys.executable)
    uv(root, "sync", "--locked", "--python", sys.executable)
    git(root, "add", ".")
    git(root, "commit", "-m", "original")
    git(root, "checkout", "-b", "candidate")
    (root / "app.py").write_text("updated\n")
    (root / "version.py").write_text("VALUE=2\n")
    (root / "pyproject.toml").write_text(
        manifest.replace("fixture-core==1.0.0", "fixture-core==2.0.0")
    )
    uv(root, "lock", "--python", sys.executable)
    git(root, "add", ".")
    git(root, "commit", "-m", "target")
    git(root, "checkout", "main")
    return root


def installed(root) -> str:
    """Read the package version from the actual project environment."""
    result = subprocess.run(
        [
            str(root / ".venv/bin/python"),
            "-c",
            "from importlib.metadata import version; import sys; "
            "sys.stdout.write(version('fixture-core'))",
        ],
        text=True,
        capture_output=True,
        timeout=15,
        check=True,
    )
    return result.stdout
