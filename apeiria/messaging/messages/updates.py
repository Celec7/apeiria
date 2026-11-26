"""Wake committed-fact readers without holding database sessions open."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable

from apeiria.messaging.types import Message, Recall

from . import queries

_HISTORY = Callable[..., Awaitable[tuple[Message, ...]]]
_RECALLS = Callable[..., Awaitable[tuple[Recall, ...]]]


def notify(listeners: set[asyncio.Event]) -> None:
    """Wake every reader after committed or uncertain message facts."""
    for listener in listeners:
        listener.set()


async def follow_updates(
    listeners: set[asyncio.Event],
    history: _HISTORY,
    recalls: _RECALLS,
    channel_id: int,
    *,
    after: int = 0,
    recall_after: int = 0,
) -> AsyncGenerator[Message | Recall]:
    """Order message pages before recall pages without merging their identities.

    Read messages before recalls on each pass. Any old message snapshot is
    yielded before deletion evidence read afterwards; later message pages
    read the committed status. A slow reader keeps only two bounded pages.
    """
    queries._bounds(after, 100)
    queries._bounds(recall_after, 100)
    changed = asyncio.Event()
    listeners.add(changed)
    try:
        while True:
            changed.clear()
            messages = await history(channel_id, after=after)
            recalled = await recalls(channel_id, after=recall_after)
            for message in messages:
                after = message.id
                yield message
            for fact in recalled:
                recall_after = fact.id
                yield fact
            if not messages and not recalled:
                try:
                    await asyncio.wait_for(changed.wait(), timeout=10)
                except TimeoutError:
                    continue
    finally:
        listeners.remove(changed)
