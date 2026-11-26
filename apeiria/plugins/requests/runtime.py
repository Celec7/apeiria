"""Bind the request owner to native NoneBot lifecycle hooks."""

import nonebot
import nonebot_plugin_localstore as store
from nonebot.adapters import Bot

from .service import Requests
from .store import Store

requests = Requests(Store(store.get_plugin_data_file("requests.sqlite3")))


@nonebot.get_driver().on_startup
async def start() -> None:
    """Open the plugin database and recover intents before processing events."""
    await requests.start()


@nonebot.get_driver().on_shutdown
async def close() -> None:
    """Join native effects and SQLite work before releasing plugin resources."""
    await requests.close()


@nonebot.get_driver().on_bot_connect
async def connected(bot: Bot) -> None:
    """Resume only never-started notices when their original source reconnects."""
    await requests.own(requests.flush(bot))
