"""Request native shutdown and replace the process only after clean resource release."""

import asyncio
import os
import signal
import sys
import threading
from collections.abc import Callable, Coroutine
from typing import Any
from uuid import uuid4

from nonebot.log import logger

_NOTICE_TOKEN = "APEIRIA_RESTART_NOTICE"


class RunError(RuntimeError):
    """Report incomplete native startup, shutdown or process replacement."""


class Restart:
    """Own one process restart request and its application cleanup evidence."""

    def __init__(self, *, managed: bool = False) -> None:
        """Bind an instance identity and process replacement ownership.

        Args:
            managed: Whether the caller invokes finish after the native Driver exits.
        """
        self.instance_id = uuid4().hex
        self.notice = os.environ.pop(_NOTICE_TOKEN, None)
        self._next_notice: str | None = None
        self.managed = managed
        self.requested = False
        self.closed = False
        self.error: BaseException | None = None
        self._pre_exec: Callable[[], Coroutine[Any, Any, None]] | None = None
        self._replace = True
        self._lock = threading.Lock()

    def register_pre_exec(
        self, callback: Callable[[], Coroutine[Any, Any, None]]
    ) -> None:
        """Register one asynchronous update step to run after shutdown and before exec.

        Args:
            callback: Work that must complete before replacing the current process.

        Raises:
            RunError: If the restart is unmanaged, already requested, or has a hook.
        """
        if not self.managed or self.requested or self._pre_exec is not None:
            message = "无法注册重启前任务：实例未托管、重启已请求或任务已存在"
            raise RunError(message)
        self._pre_exec = callback

    def request(self) -> None:
        """Ask the running native Driver to exit without closing its resources early."""
        with self._lock:
            if self.requested:
                return
            self._replace = True
            self._request(None)

    def shutdown(self) -> None:
        """Ask the native Driver to exit without replacing this process."""
        with self._lock:
            if self.requested:
                return
            self._replace = False
            self._request(None)

    def request_notice(self, token: str) -> None:
        """Request one restart carrying a notification identity into its successor."""
        with self._lock:
            if self.requested:
                message = "重启已在进行，本次未创建重启通知"
                raise RunError(message)
            self._request(token)

    def _request(self, token: str | None) -> None:
        """Signal native shutdown under the request lock and retain its identity."""
        handler = signal.getsignal(signal.SIGINT)
        if handler in (
            signal.SIG_DFL,
            signal.SIG_IGN,
            signal.default_int_handler,
            None,
        ):
            message = "原生 Driver 尚未运行，无法请求重启"
            raise RunError(message)
        self.requested = True
        self._next_notice = token
        logger.info("Restart requested; waiting for native shutdown")
        try:
            os.kill(os.getpid(), signal.SIGINT)
        except OSError:
            self.requested = False
            self._next_notice = None
            raise

    def finish(self) -> None:
        """Replace the current invocation only when application cleanup succeeded."""
        if self.error is not None:
            message = (
                "应用启动或关闭未正常完成，已停止重启；请检查日志并处理资源清理错误"
            )
            raise RunError(message) from self.error
        if not self.requested:
            return
        if not self.closed:
            message = "尚未确认应用资源已关闭，拒绝替换进程"
            raise RunError(message)
        if not self._replace:
            logger.info(
                "Native shutdown complete; detached updater will replace this instance"
            )
            return
        if self._pre_exec is not None:
            logger.info(
                "Native shutdown and cleanup complete; preparing process replacement"
            )
            try:
                asyncio.run(self._pre_exec())
            except Exception as exc:
                logger.exception("Pre-exec update preparation failed")
                message = "更新准备失败，未执行 exec；请检查操作记录并人工恢复"
                raise RunError(message) from exc
        logger.info("Native shutdown and application cleanup complete; restarting")
        sys.stdout.flush()
        sys.stderr.flush()
        previous = os.environ.get(_NOTICE_TOKEN)
        try:
            if self._next_notice is None:
                os.environ.pop(_NOTICE_TOKEN, None)
            else:
                os.environ[_NOTICE_TOKEN] = self._next_notice
            executable = sys.executable
            arguments = [sys.executable, *sys.orig_argv[1:]]
            os.execv(executable, arguments)
        finally:
            if previous is None:
                os.environ.pop(_NOTICE_TOKEN, None)
            else:
                os.environ[_NOTICE_TOKEN] = previous
