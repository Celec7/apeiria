"""Run mechanical memory maintenance without reinterpreting chat content."""

import asyncio

from apeiria.failure import report_failure
from apeiria.memory.ports import MemoryMessageFacts

from .index import MemoryIndex
from .records import MemoryRecords

MAINTENANCE_POLL_SECONDS = 30.0
MAINTENANCE_CHANNEL_PAGE = 100
MAINTENANCE_PAGE = 64


class MemoryMaintenance:
    """Advance source invalidation cursors and derived index repair."""

    def __init__(
        self,
        messages: MemoryMessageFacts,
        records: MemoryRecords,
        index: MemoryIndex,
    ) -> None:
        """Bind source facts, the memory transaction owner and derived index."""
        self._messages = messages
        self._records = records
        self._index = index
        self._task: asyncio.Task[None] | None = None
        self._after_channel = 0
        self._closing = False

    def start(self) -> None:
        """Start the single in-process maintenance loop once."""
        if self._task is None and not self._closing:
            self._task = asyncio.create_task(
                self._run(), name="apeiria-memory-maintenance"
            )

    async def close(self, timeout: float) -> None:  # noqa: ASYNC109 - owner API.
        """Cancel the loop and wait for the current transaction to settle."""
        self._closing = True
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=timeout)
        except TimeoutError:
            await asyncio.gather(task, return_exceptions=True)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)

    async def run_once(self) -> None:
        """Advance one bounded channel page and one index repair page."""
        if self._closing:
            return
        channels = await self._messages.channels(
            after=self._after_channel, limit=MAINTENANCE_CHANNEL_PAGE
        )
        if not channels and self._after_channel:
            self._after_channel = 0
            channels = await self._messages.channels(limit=MAINTENANCE_CHANNEL_PAGE)
        for channel in channels:
            await self._channel(channel.id)
        self._after_channel = (
            channels[-1].id if len(channels) >= MAINTENANCE_CHANNEL_PAGE else 0
        )
        await self._index.rebuild(limit=MAINTENANCE_PAGE)

    async def _channel(self, channel_id: int) -> None:
        """Process one page of recall evidence and one evidence scan page."""
        recall_cursor, evidence_cursor = await self._records.maintenance_state(
            channel_id
        )
        recalls = await self._messages.recalls(
            channel_id, after=recall_cursor, limit=MAINTENANCE_PAGE
        )
        for recall in recalls:
            message = await self._messages.find(
                recall.channel, direction="in", external_id=recall.external_id
            )
            if message is not None:
                await self._records.erase_source(
                    message.channel_id,
                    message.seq,
                    actor="maintenance",
                    reason="user_request",
                    tombstone=False,
                )
        if recalls:
            recall_cursor = recalls[-1].id
            await self._records.advance_maintenance(
                channel_id,
                recall_cursor=recall_cursor,
                evidence_cursor=evidence_cursor,
            )

        page = await self._records.evidence_sources(
            channel_id, evidence_cursor, MAINTENANCE_PAGE
        )
        last = evidence_cursor
        for rowid, _memory_id, evidence_channel, seq, message_id in page:
            last = rowid
            message = await self._messages.get(message_id)
            if message is not None and not message.cleared:
                continue
            await self._records.erase_source(
                evidence_channel,
                seq,
                actor="maintenance",
                reason="source_deleted",
                tombstone=message is None or message.cleared,
            )
        if len(page) < MAINTENANCE_PAGE:
            last = 0
        if page:
            await self._records.advance_maintenance(
                channel_id,
                recall_cursor=recall_cursor,
                evidence_cursor=last,
            )

    async def _run(self) -> None:
        """Poll mechanically until shutdown, retaining failures as one cycle gaps."""
        failures = 0
        while not self._closing:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - maintenance cannot stop the app.
                failures += 1
                report_failure("Memory maintenance", failures, exc)
            else:
                failures = 0
            await asyncio.sleep(MAINTENANCE_POLL_SECONDS)
