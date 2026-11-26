"""Verify model catalog, protocols, retry, ledger and settings."""

import asyncio

from apeiria.credentials import Credentials
from apeiria.db import Database, initialize
from apeiria.models import (
    ModelSettings,
)
from apeiria.models.embedding.service import EmbeddingService
from apeiria.models.service import Models
from tests.support.models import endpoint as endpoint


async def test_model_settings_apply_to_new_calls(tmp_path, monkeypatch) -> None:
    """Serialize settings publication and keep the latest applied revision."""
    path = tmp_path / "models.sqlite"
    initialize(path)
    database = Database(path)
    models = Models(
        ModelSettings(enabled=True, retries=1),
        database.gate,
        Credentials(tmp_path / "credentials"),
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def blocked(_embedding: EmbeddingService) -> None:
        entered.set()
        await release.wait()

    monkeypatch.setattr(EmbeddingService, "release_if_retired", blocked)
    try:
        first = asyncio.create_task(models.apply_settings(ModelSettings(retries=1)))
        await entered.wait()
        second = asyncio.create_task(models.apply_settings(ModelSettings(retries=2)))
        await asyncio.sleep(0)
        assert not second.done()
        assert models.settings_snapshot().retries == 1
        release.set()
        await asyncio.gather(first, second)
        assert models.settings_snapshot().retries == 2
    finally:
        release.set()
        await models.close()
        await database.close()
