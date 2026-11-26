"""Provide scheduler probes and input builders for Harness runtime tests."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass, field

from apeiria.harness import Run
from apeiria.harness.facts.runs import Runs
from apeiria.messaging import ChannelKey, MessageRef, NewMessage
from apeiria.messaging.messages import Messages

NATIVE_SCOPE: ContextVar[str | None] = ContextVar("fixture_native_scope", default=None)


@dataclass
class Probe:
    """Observe scheduling around actual committed Run transitions."""

    runs: Runs
    entered: asyncio.Queue = field(default_factory=asyncio.Queue)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    executing: set[int] = field(default_factory=set)
    maximum: int = 0
    completed: list[str] = field(default_factory=list)
    inherited: list[str | None] = field(default_factory=list)
    background_cancellations: list[str] = field(default_factory=list)
    background_close_count: int = 0
    stopped_background_channels: list[int] = field(default_factory=list)

    async def execute(self, run: Run, _model, **_options: object) -> Run:
        """Hold one claimed run until its owned barrier permits settlement."""
        self.inherited.append(NATIVE_SCOPE.get())
        assert run.channel_id not in self.executing
        self.executing.add(run.channel_id)
        self.maximum = max(self.maximum, len(self.executing))
        await self.entered.put(run)
        try:
            await self.release.wait()
            result = await self.runs.finish(run.id, "silent")
            self.completed.append(run.id)
        except asyncio.CancelledError:
            await self.runs.finish(run.id, "cancelled")
            raise
        else:
            return result
        finally:
            self.executing.remove(run.channel_id)

    @property
    def background_tasks(self) -> Probe:
        """Return the same fake as the owned task store."""
        return self

    async def recover(self) -> None:
        """Represent a runner with no durable background task fixtures."""

    async def cancel_run(self, run_id: str) -> None:
        """Represent a runner with no local background task fixtures."""
        self.background_cancellations.append(run_id)

    async def cancel_channel(self, channel_id: int) -> None:
        """Observe channel-level cleanup even when no Run is active."""
        self.stopped_background_channels.append(channel_id)

    async def close(self) -> None:
        """Represent a runner with no local background task fixtures."""
        self.background_close_count += 1


async def incoming(messages: Messages, text="hello", target="room") -> MessageRef:
    """Commit a genuine input under one stable native conversation identity."""
    return (
        await messages.record(
            NewMessage(
                channel=ChannelKey(
                    platform="fixture", bot="bot", kind="group", target=target
                ),
                direction="in",
                sender="alice",
                sender_kind="user",
                text=text,
            )
        )
    ).message.ref
