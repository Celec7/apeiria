"""Serve the small update status page while the application is being replaced."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import history, tokens

PROGRESS_PREFIX = "/api/updates/progress/"
TOKEN_HEADER = "X-Apeiria-Update-Token"
HTML = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>正在更新 Apeiria</title>
<body style="font:16px system-ui;margin:3rem;max-width:42rem">
<h1>正在更新</h1><p id="state">正在连接更新器…</p><pre id="log"></pre>
<script>
const token = sessionStorage.getItem("apeiria-update-token");
async function poll() {
  try {
    const response = await fetch("/api/updates/progress/__ID__", {
      headers: token ? {"X-Apeiria-Update-Token": token} : {}
    });
    if (response.status === 200) {
      const value = await response.json();
      document.querySelector("#state").textContent = value.phase;
      document.querySelector("#log").textContent = (value.logs || []).join("\\n");
      if (value.phase === "committed" || value.phase === "rolled_back") {
        location.reload();
        return;
      }
    }
  } catch (_) {}
  setTimeout(poll, 1000);
}
poll();
</script></body></html>"""


def progress_payload(root: Path, identity: str) -> bytes:
    """Return one bounded progress view shared by the updater and successor app."""
    record = history.read(root, identity)
    logs = [entry.text for entry in history.entries(root, identity)[-20:]]
    return json.dumps(
        {
            "id": record.id,
            "phase": record.phase,
            "target_ref": record.target_ref,
            "error": record.error,
            "updated_at": record.updated_at,
            "logs": logs,
        },
        ensure_ascii=False,
    ).encode()


class _Server(ThreadingHTTPServer):
    """Expose the status owner to the stdlib request handler."""

    owner: StatusServer


class _Handler(BaseHTTPRequestHandler):
    """Answer only the status and health paths required during handoff."""

    def do_GET(self) -> None:  # noqa: PLR0911 - stdlib route dispatch.
        """Return status JSON, health, or the minimal updater page."""
        owner = getattr(self.server, "owner", None)
        if not isinstance(owner, StatusServer):
            self._send(404, "application/json", b'{"detail":"not found"}')
            return
        if self.path in {"/", "/index.html"}:
            body = HTML.replace("__ID__", owner.identity).encode()
            self._send(200, "text/html; charset=utf-8", body)
            return
        if self.path == "/healthz":
            try:
                record = history.read(owner.root, owner.identity)
            except ValueError, OSError:
                self._send(503, "application/json", b'{"detail":"update unavailable"}')
                return
            code = 503 if record.phase in {"applying", "verifying"} else 200
            body = json.dumps({"phase": record.phase}).encode()
            self._send(code, "application/json", body)
            return
        if not self.path.startswith(PROGRESS_PREFIX):
            self._send(404, "application/json", b'{"detail":"not found"}')
            return
        if self.path.removeprefix(PROGRESS_PREFIX) != owner.identity:
            self._send(404, "application/json", b'{"detail":"not found"}')
            return
        token = self.headers.get(TOKEN_HEADER)
        if not tokens.matches(token, owner.token_hash, expires_at=owner.expires_at):
            self._send(401, "application/json", b'{"detail":"unauthorized"}')
            return
        try:
            body = progress_payload(owner.root, owner.identity)
        except ValueError, OSError:
            self._send(503, "application/json", b'{"detail":"update unavailable"}')
            return
        self._send(200, "application/json", body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002, ARG002
        """Keep the temporary server out of the standard request log."""
        return

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        """Write one bounded response with no shared mutable state."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


class StatusServer:
    """Own one temporary HTTP listener on the application's public address."""

    def __init__(
        self,
        root: Path,
        identity: str,
        *,
        token_hash: str,
        expires_at: float,
        host: str,
        port: int,
    ) -> None:
        """Bind the retained record and the address that will be handed over."""
        self.root = root
        self.identity = identity
        self.token_hash = token_hash
        self.expires_at = expires_at
        self.host = host
        self.port = port
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the temporary server; binding failure leaves it unavailable."""
        server = _Server((self.host, self.port), _Handler)
        server.owner = self
        self._server = server
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def bound_port(self) -> int:
        """Return the actual listener port after binding, including port zero."""
        if self._server is None:
            raise RuntimeError("更新状态服务尚未启动")
        return int(self._server.server_address[1])

    def stop(self) -> None:
        """Release the public port before the successor application starts."""
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)
