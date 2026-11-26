"""Enumerate current group members through the Base platform boundary."""

import asyncio
import time
from collections.abc import Awaitable, Callable

from apeiria.messaging.types import Channel, MemberDirectory

MAX_CACHED_CHANNELS = 256
CACHE_TTL_SECONDS = 60.0
FAILURE_TTL_SECONDS = 5.0

MemberReader = Callable[[Channel], Awaitable[MemberDirectory]]


async def uninfo_members(channel: Channel) -> MemberDirectory:
    """Read bounded current-group profiles through resolved platform actions."""
    if channel.kind != "group":
        return MemberDirectory(available=False, complete=False)
    import nonebot

    bot = nonebot.get_bots().get(channel.bot)
    if bot is None:
        return MemberDirectory(available=False, complete=False)
    from apeiria.messaging.adapters.contracts import NativeHandles, OperationContext
    from apeiria.messaging.adapters.registry import actions_for_bot, platform_key
    from apeiria.platforms.values import SceneRef

    platform = actions_for_bot(bot)
    return await platform.query_members(
        OperationContext(
            platform=platform_key(bot),
            bot_id=channel.bot,
            scene=SceneRef("group", channel.target),
            handles=NativeHandles(bot),
        )
    )


class MemberSnapshots:
    """Own short-lived per-channel directory caching and concurrent coalescing."""

    def __init__(
        self,
        reader: MemberReader = uninfo_members,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Bind the native reader without enumerating any group at construction."""
        self._reader = reader
        self._clock = clock or time.monotonic
        self._cache: dict[int, tuple[float, MemberDirectory]] = {}
        self._pending: dict[int, asyncio.Task[MemberDirectory]] = {}

    async def get(self, channel: Channel, *, fresh: bool = False) -> MemberDirectory:
        """Return one channel's snapshot or join the in-flight enumeration."""
        if channel.kind != "group":
            return MemberDirectory(available=False, complete=False)
        now = self._clock()
        cached = self._cache.get(channel.id)
        if not fresh and cached is not None and cached[0] > now:
            return cached[1]
        pending = self._pending.get(channel.id)
        if pending is not None:
            return await asyncio.shield(pending)
        task = asyncio.create_task(self._load(channel))
        self._pending[channel.id] = task
        try:
            return await asyncio.shield(task)
        finally:
            if self._pending.get(channel.id) is task:
                self._pending.pop(channel.id, None)

    async def _load(self, channel: Channel) -> MemberDirectory:
        """Enumerate once and cache success or a short failure window."""
        try:
            directory = await self._reader(channel)
        except Exception:  # noqa: BLE001 - platform failure means fail closed.
            directory = MemberDirectory(available=False, complete=False)
        ttl = (
            CACHE_TTL_SECONDS
            if directory.available and directory.complete
            else FAILURE_TTL_SECONDS
        )
        now = self._clock()
        for key, (expiry, _) in tuple(self._cache.items()):
            if expiry <= now:
                self._cache.pop(key, None)
        while len(self._cache) >= MAX_CACHED_CHANNELS:
            self._cache.pop(next(iter(self._cache)))
        self._cache[channel.id] = (now + ttl, directory)
        return directory
