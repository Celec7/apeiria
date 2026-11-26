"""Expose a private local control channel for running-instance CLI updates."""

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING

from apeiria.updates.types import UpdateError

if TYPE_CHECKING:
    from apeiria.restart import Restart
    from apeiria.updates.service import Engine

SOCKET = "data/updates/control.sock"
MAX_MESSAGE = 65536


class ControlServer:
    """Accept one local CLI command while the Web instance is running."""

    def __init__(
        self,
        root: Path,
        engine: Engine,
        restart: Restart,
    ) -> None:
        """Bind the application root, update engine and restart owner."""
        self.root = root
        self.engine = engine
        self.restart = restart
        self.path = root / SOCKET
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        """Create a private Unix socket without replacing unrelated state."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        self._server = await asyncio.start_unix_server(
            self._handle, path=self.path, limit=MAX_MESSAGE
        )
        self.path.chmod(0o600)

    async def close(self) -> None:
        """Stop accepting local commands and remove the socket."""
        server = self._server
        self._server = None
        if server is not None:
            server.close()
            await server.wait_closed()
        self.path.unlink(missing_ok=True)

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Read one bounded command and report a non-sensitive result."""
        try:
            raw = await reader.readline()
            if len(raw) > MAX_MESSAGE:
                raise UpdateError("本地更新控制消息过大")  # noqa: TRY301
            command = json.loads(raw)
            if not isinstance(command, dict) or command.get("action") != "apply":
                raise UpdateError("本地更新控制命令无效")  # noqa: TRY301
            identity = command.get("id")
            if not isinstance(identity, str):
                raise UpdateError("本地更新控制缺少操作标识")  # noqa: TRY301
            if not self.restart.managed or self.restart.requested:
                raise UpdateError("当前实例不能接纳更新后重启")  # noqa: TRY301
            record = await self.engine.apply(identity, self.restart)
            payload = {
                "ok": True,
                "record": record.model_dump(mode="json", exclude={"token_hash"}),
            }
        except (UpdateError, ValueError, OSError, json.JSONDecodeError) as exc:
            payload = {"ok": False, "error": str(exc)}
        writer.write(json.dumps(payload, ensure_ascii=False).encode() + b"\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()
