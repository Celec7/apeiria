"""Own shared native-callback stores for optional Adapter contract checks."""

from collections.abc import AsyncIterator

import pytest
from nonebot.adapters import Bot as BaseBot
from nonebot.message import _event_preprocessors

from apeiria.db import Database, initialize
from apeiria.messaging.messages import Messages
from apeiria.messaging.native.hooks import install


@pytest.fixture
async def messages(tmp_path) -> AsyncIterator[Messages]:
    """Own a real store and restore native global observer bindings after each test."""
    path = tmp_path / "messages.sqlite"
    initialize(path)
    database = Database(path)
    value = Messages(database.gate)
    hooks = BaseBot._called_api_hook.copy()
    preprocessors = _event_preprocessors.copy()
    install(value)
    try:
        yield value
    finally:
        BaseBot._called_api_hook.clear()
        BaseBot._called_api_hook.update(hooks)
        _event_preprocessors.clear()
        _event_preprocessors.update(preprocessors)
        await database.close()
