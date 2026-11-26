"""Own bounded repeat rounds and synchronous attempt admission."""

import random
import time
from collections import OrderedDict
from dataclasses import dataclass

from .config import Options

MAX_GROUPS = 10000

IDLE_SECONDS = 300


@dataclass
class Round:
    """Keep only one content digest and finite counting state per source group."""

    content: bytes | None
    user: str
    count: int
    attempted: bool
    seen: float
    last_attempt: float | None = None


class Rounds:
    """Claim send attempts synchronously before the native handler can yield."""

    def __init__(self) -> None:
        """Start with no process-local conversational state."""
        self._groups: OrderedDict[tuple[str, ...], Round] = OrderedDict()

    def advance(
        self,
        key: tuple[str, ...],
        content: bytes | None,
        user: str,
        options: Options,
    ) -> bool:
        """Count alternating senders and claim at most one attempt in a round."""
        now = time.monotonic()
        ttl = max(IDLE_SECONDS, options.cooldown)
        while self._groups and now - next(iter(self._groups.values())).seen >= ttl:
            self._groups.popitem(last=False)
        previous = self._groups.pop(key, None)
        if previous is None or previous.content != content or content is None:
            state = Round(
                content=content,
                user=user,
                count=1,
                attempted=False,
                seen=now,
                last_attempt=previous.last_attempt if previous else None,
            )
        else:
            state = previous
            state.seen = now
            if state.user == user:
                self._groups[key] = state
                return False
            state.user = user
            state.count = min(state.count + 1, options.threshold)
        self._groups[key] = state
        if len(self._groups) > MAX_GROUPS:
            self._groups.popitem(last=False)
        if (
            content is None
            or state.count < options.threshold
            or state.attempted
            or (
                state.last_attempt is not None
                and now - state.last_attempt < options.cooldown
            )
            or random.random() >= options.probability
        ):
            return False
        state.attempted = True
        state.last_attempt = now
        return True
