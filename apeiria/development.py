"""Watch owned source directories and request native application restarts."""

import threading
from collections.abc import Callable, Sequence
from importlib.util import cache_from_source
from pathlib import Path

from nonebot.log import logger
from watchfiles import PythonFilter, watch

from apeiria.restart import RunError


class Watcher:
    """Own a source watcher thread from native startup through cleanup."""

    def __init__(
        self,
        paths: Sequence[Path],
        changed: Callable[[], None],
        *,
        inhibit: Path | None = None,
    ) -> None:
        """Bind existing source roots and a callback that requests native shutdown."""
        self.paths = tuple(dict.fromkeys(path.resolve() for path in paths))
        self._changed = changed
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None
        self._inhibit = inhibit
        self._generation: bytes | None = None

    def _marker(self) -> bytes | None:
        """Read the update generation, distinguishing an absent marker."""
        try:
            return self._inhibit.read_bytes() if self._inhibit else None
        except FileNotFoundError:
            return None

    def start(self) -> None:
        """Start monitoring and wait until the native filesystem watcher is ready."""
        if self._thread is not None or self._stop.is_set():
            message = "源码监听器不能重复启动"
            raise RunError(message)
        self._generation = self._marker()
        self._thread = threading.Thread(target=self._watch, name="apeiria-sources")
        self._thread.start()
        if not self._ready.wait(5):
            message = "源码监听器未能准备完成"
            raise RunError(message)
        if self._error is not None:
            message = "无法监听源码目录"
            raise RunError(message) from self._error
        logger.info("Watching source directories: {}", ", ".join(map(str, self.paths)))

    def close(self) -> None:
        """Stop monitoring and join the thread before resource release."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
            if self._thread.is_alive():
                message = "源码监听线程尚未退出，不能确认关闭完成"
                raise RunError(message)
        if self._error is not None:
            message = "源码监听失败；请检查目录后重新启动"
            raise RunError(message) from self._error

    def _watch(self) -> None:
        """Monitor changes once and retain failures for the cleanup owner."""
        try:
            for changes in watch(
                *self.paths,
                watch_filter=PythonFilter(extra_extensions=(".pyi", ".toml", ".cfg")),
                stop_event=self._stop,
                rust_timeout=100,
                yield_on_timeout=True,
                debounce=200,
                step=50,
                raise_interrupt=False,
            ):
                self._ready.set()
                if changes and not self._stop.is_set():
                    if self._marker() != self._generation:
                        logger.info(
                            "Application update changed sources; "
                            "automatic reload is suspended until the next launch"
                        )
                        return
                    for _, path in changes:
                        if path.endswith(".py"):
                            Path(cache_from_source(path)).unlink(missing_ok=True)
                    self._changed()
                    return
        except Exception as exc:  # noqa: BLE001 - retain thread failures for close().
            self._failed(exc)
        finally:
            self._ready.set()

    def _failed(self, exc: Exception) -> None:
        """Retain watcher failure unless an update deliberately stopped reloading."""
        try:
            updated = self._marker() != self._generation
        except OSError:
            self._error = exc
            logger.exception("Update marker unavailable; automatic reload suspended")
            return
        if updated:
            logger.info("Source watching stopped for application update")
            return
        self._error = exc
        logger.opt(exception=exc).error("Source watcher failed")
        if self._ready.is_set() and not self._stop.is_set():
            try:
                self._changed()
            except RunError, OSError:
                logger.exception(
                    "Could not request native shutdown after watcher failure"
                )
