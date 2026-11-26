"""Provide an authenticated in-process Web application for tests."""

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from apeiria.access.service import Access
from apeiria.admin import set_password
from apeiria.credentials import Credentials
from apeiria.db import Database, initialize
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.install.mutations import Mutations
from apeiria.extensions.inventory.catalog import Catalog
from apeiria.extensions.runtime.jobs import Jobs
from apeiria.logs import Logs
from apeiria.messaging import Message
from apeiria.messaging.attachments.store import Attachments
from apeiria.messaging.messages import Messages
from apeiria.restart import Restart
from apeiria.superusers.claims import Claims
from apeiria.superusers.service import Superusers
from apeiria.updates.service import Engine
from apeiria.web.app import mount
from apeiria.web.auth import Auth
from apeiria.web.settings import WebSettingsSaves
from apeiria.webchat import Chat
from tests.support.state import install_state

PASSWORD = "test-password-long-enough"


@pytest.fixture
async def app(tmp_path) -> AsyncIterator[FastAPI]:
    initialize(tmp_path / "db.sqlite")
    database = Database(tmp_path / "db.sqlite")
    restart = Restart()
    set_password(tmp_path / "data/admin.json", "admin", PASSWORD, create=True)
    app = FastAPI()
    messages = Messages(database.gate)

    async def receive(_message: Message) -> None:
        return

    attachments = Attachments(
        database.gate,
        tmp_path / "attachments",
        references=messages,
        media=messages,
    )
    chat = Chat(database.gate, messages, attachments, receive)
    await chat.start()
    catalog = Catalog(tmp_path)
    jobs = Jobs()
    mutations = Mutations()
    engine = Engine(tmp_path, database=database.path)
    logs = Logs(tmp_path)
    logs.start()
    superusers = Superusers()
    credentials = Credentials(tmp_path / "data")
    webtools_saves = WebSettingsSaves(
        tmp_path / "data/config.yaml", tmp_path, credentials
    )
    webtools_saves.start()
    state = install_state(
        app,
        root=tmp_path,
        config_revision="",
        applied_config=None,
        database=database,
        logs=logs,
        catalog=catalog,
        credentials=credentials,
        messages=messages,
        chat=chat,
        access=Access(database.gate),
        attachments=attachments,
        jobs=jobs,
        mutations=mutations,
        extension_revision=Environment(tmp_path).revision(),
        restart=restart,
        engine=engine,
        superusers=superusers,
        claims=Claims(tmp_path, superusers),
        auth=Auth(database, tmp_path / "data/admin.json"),
        webtools_saves=webtools_saves,
        models=SimpleNamespace(settings_snapshot=lambda: None),
    )
    mount(app, state)
    try:
        yield app
    finally:
        await webtools_saves.close()
        await catalog.close()
        await jobs.close()
        await chat.close()
        await database.close()
        logs.close()


@pytest.fixture
async def client(app) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
