"""Own bounded per-user relay admission."""

import time
from collections import OrderedDict, deque

from nonebot.log import logger

from .config import Options

MAX_USERS = 10000


class Limit:
    """Atomically reserve bounded per-platform user attempts before any await."""

    def __init__(self) -> None:
        """Keep only recent admitted timestamps in recency order."""
        self._users: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()

    def claim(self, key: tuple[str, str], options: Options) -> bool:
        """Reserve one attempt or refuse without evicting another active limit."""
        if options.count == 0:
            return True
        now = time.monotonic()
        cutoff = now - options.window
        while self._users and next(iter(self._users.values()))[-1] <= cutoff:
            self._users.popitem(last=False)
        history = self._users.get(key)
        if history is None:
            if len(self._users) >= MAX_USERS:
                logger.warning("Relay admission capacity reached; new sender refused")
                return False
            history = deque()
        while history and history[0] <= cutoff:
            history.popleft()
        if len(history) >= options.count:
            return False
        history.append(now)
        self._users[key] = history
        self._users.move_to_end(key)
        return True
