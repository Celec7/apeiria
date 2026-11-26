"""Verify management configuration, diagnostics, extensions, updates and restart."""

import pytest

from apeiria import config
from tests.support.update_execution import project as project


@pytest.mark.slow
async def test_update_apply_and_rollback(project, monkeypatch) -> None:
    """Restore checkout, frontend and database when an update rolls back."""
    from apeiria import db
    from apeiria.extensions.environment.environment import Environment
    from apeiria.updates.execution import apply
    from apeiria.updates.inspect.git import Repository
    from apeiria.updates.records import history, tokens
    from apeiria.updates.records.model import UpdateRecord

    config.initialize(project / "data/config.yaml")
    db.initialize(project / "data/apeiria.db")
    old_dist = project / "webui/dist"
    old_dist.mkdir(parents=True)
    (old_dist / "index.html").write_text("old")
    new_dist = project / "next-dist"
    new_dist.mkdir()
    (new_dist / "index.html").write_text("new")

    preview = await Repository(project).preview("candidate")
    _token, token_hash, expires = tokens.mint()
    record = UpdateRecord(
        id="a" * 32,
        channel="dev",
        target_ref="candidate",
        preview=preview,
        frontend_kind="build",
        frontend_dist=new_dist,
        token_hash=token_hash,
        token_expires_at=expires,
        created_at=1.0,
        updated_at=1.0,
    )
    history.save(project, record)

    async def no_sync(_repository, _descriptor) -> None:
        return None

    async def no_reconcile(_self) -> None:
        return None

    monkeypatch.setattr(apply, "sync", no_sync)
    monkeypatch.setattr(Environment, "reconcile", no_reconcile)
    record = await apply.snapshot(project, record)
    assert record.database_backup is not None
    record = await apply.install(project, record, 0)
    assert (project / "app.py").read_text() == "updated\n"
    assert (old_dist / "index.html").read_text() == "new"
    record = await apply.rollback(project, record, 0, restore_database=True)
    assert record.phase == "rolled_back"
    assert (project / "app.py").read_text() == "original\n"
    assert (old_dist / "index.html").read_text() == "old"
    assert (await Repository(project).status()).head == record.base_commit


async def test_update_preflight_health_and_failure() -> None:
    """Accept a healthy candidate and reject an unhealthy one."""
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    from apeiria.preflight import verify_health
    from apeiria.updates import UpdateError

    healthy = FastAPI()

    @healthy.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    await verify_health(healthy, seconds=10)

    unhealthy = FastAPI()

    @unhealthy.get("/healthz")
    async def bad_health() -> JSONResponse:
        return JSONResponse({"status": "bad"}, status_code=503)

    with pytest.raises(UpdateError, match="健康检查"):
        await verify_health(unhealthy, seconds=10)


def _update_record(tmp_path):
    """Create one retained update record with a valid status token."""
    import time
    from uuid import uuid4

    from apeiria.updates.records import history, tokens
    from apeiria.updates.records.model import UpdateRecord
    from apeiria.updates.types import (
        Bundle,
        CandidateInputs,
        Commit,
        Preview,
        Snapshot,
    )

    token, token_hash, expiry = tokens.mint()
    source = Snapshot(head="a" * 40, branch="main", changes=(), revision="b" * 64)
    target = Commit(id="c" * 40, subject="target", timestamp=1)
    value = UpdateRecord(
        id=uuid4().hex,
        channel="stable",
        target_ref="v1.2.3",
        preview=Preview(
            source=source,
            target=target,
            incoming=1,
            outgoing=0,
            changes=(),
            protected_paths=(),
            submodules=(),
            untracked_conflicts=(),
        ),
        candidate=CandidateInputs(config_revision="d" * 64, extension_revision=None),
        frontend_kind="release",
        frontend=Bundle(
            url="https://example.test/webui.zip",
            sha256="e" * 64,
            source_revision="c" * 40,
            backend_version="1.2.3",
        ),
        token_hash=token_hash,
        token_expires_at=expiry,
        created_at=time.time(),
        updated_at=time.time(),
    )
    return history.save(tmp_path, value), token


def test_update_status_requires_token_and_rejects_expiry(tmp_path) -> None:
    """Protect progress with a short-lived token and reject expiry."""
    import time

    import httpx

    from apeiria.updates.records import history
    from apeiria.updates.records.status import StatusServer

    value, token = _update_record(tmp_path)
    server = StatusServer(
        tmp_path,
        value.id,
        token_hash=value.token_hash,
        expires_at=value.token_expires_at,
        host="127.0.0.1",
        port=0,
    )
    server.start()
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{server.bound_port}", timeout=5
        ) as client:
            assert client.get("/api/updates/progress/" + value.id).status_code == 401
            response = client.get(
                "/api/updates/progress/" + value.id,
                headers={"X-Apeiria-Update-Token": token},
            )
            assert response.status_code == 200
            assert response.json()["phase"] == "prepared"
    finally:
        server.stop()

    expired, expired_token = _update_record(tmp_path)
    history.update(
        tmp_path,
        history.read(tmp_path, expired.id).model_copy(
            update={"token_expires_at": time.time() - 1}
        ),
    )
    server = StatusServer(
        tmp_path,
        expired.id,
        token_hash=expired.token_hash,
        expires_at=time.time() - 1,
        host="127.0.0.1",
        port=0,
    )
    server.start()
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{server.bound_port}", timeout=5
        ) as client:
            response = client.get(
                "/api/updates/progress/" + expired.id,
                headers={"X-Apeiria-Update-Token": expired_token},
            )
        assert response.status_code == 401
    finally:
        server.stop()
