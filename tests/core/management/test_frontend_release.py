"""Verify management configuration, diagnostics, extensions, updates and restart."""

import hashlib
import json
from importlib.metadata import version

import pytest

from apeiria.frontend import Frontend, FrontendError, pack
from tests.support.update_execution import project as project


def _build(path):
    path.mkdir()
    (path / "assets").mkdir()
    (path / "index.html").write_text(
        '<script type="module" src="./assets/app.js"></script>'
    )
    (path / "assets/app.js").write_text("first")
    return path


def test_frontend_release_switch_is_atomic(tmp_path) -> None:
    """Reject corrupt bytes before retaining a partial release directory."""
    source = _build(tmp_path / "build")
    archive = tmp_path / "release.zip"
    digest = pack(source, archive)
    assert digest == hashlib.sha256(archive.read_bytes()).hexdigest()
    frontend = Frontend(tmp_path / "app")
    release = frontend.prepare(
        archive,
        sha256=digest,
        backend_version=version("apeiria_bot"),
    )
    assert (frontend.releases / release.id / "index.html").is_file()
    before = sorted(frontend.releases.iterdir())
    with pytest.raises(FrontendError, match="SHA-256"):
        frontend.prepare(archive, sha256="0" * 64)
    assert sorted(frontend.releases.iterdir()) == before
    manifest = json.loads(
        (frontend.releases / release.id / "webui-manifest.json").read_text()
    )
    assert manifest["schema"] == 1
