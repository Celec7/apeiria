"""Keep business events closed until a successor update is committed."""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from nonebot.exception import IgnoredException
from nonebot.message import event_preprocessor

from . import history


class UpdateGate:
    """Pause native business events while one update is being verified."""

    def __init__(
        self, root: Path, identity: str, *, committed: Callable[[], None] | None = None
    ) -> None:
        """Bind the one update whose commit releases this process."""
        self.root = root
        self.identity = identity
        self._committed = committed
        self.active = True
        self._task: asyncio.Task[None] | None = None

    def bind(self, committed: Callable[[], None]) -> None:
        """Install the write gate release owned by the assembled database."""
        self._committed = committed

    @classmethod
    def from_root(cls, root: Path) -> UpdateGate | None:
        """Create a gate only when the previous process left an update marker."""
        identity = history.current(root)
        return None if identity is None else cls(root, identity)

    def install(self) -> None:
        """Reject native events before matchers while verification is pending."""
        if not self.active:
            return

        @event_preprocessor
        async def _blocked(_bot: object, _event: object, _state: object) -> None:
            """Keep platform and WebChat input out of business handlers."""
            if self.active:
                raise IgnoredException("应用更新验证中，暂不处理业务事件")

    async def start(self) -> None:
        """Watch the retained record and release the gate on a terminal phase."""
        if self._task is None:
            self._task = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        """Poll the durable phase so the updater, not this process, decides commit."""
        while self.active:
            try:
                record = history.read(self.root, self.identity)
            except ValueError, OSError:
                await asyncio.sleep(0.5)
                continue
            if record.phase in {"committed", "rolled_back", "failed"}:
                self.active = False
                if self._committed is not None:
                    self._committed()
                return
            await asyncio.sleep(0.5)

    async def close(self) -> None:
        """Release the gate and stop its watcher during normal shutdown."""
        self.active = False
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
