"""Own transient extension jobs independently of request connections."""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import uuid4

from apeiria.extensions.types import (
    ExtensionError,
    InstallResult,
    JobKind,
    JobStatus,
    JobView,
    UninstallResult,
    UpdateResult,
)

__all__ = ["JobResult", "Jobs"]

type JobResult = InstallResult | UpdateResult | UninstallResult

_SETTLED_LIMIT = 100
"""Retain this many succeeded or cancelled jobs beyond those needing attention."""

_EVICTABLE: frozenset[JobStatus] = frozenset({"cancelled", "succeeded"})


class Jobs:
    """Keep bounded in-process job state and one task per admitted job."""

    def __init__(self) -> None:
        """Create an empty job registry without starting work."""
        self._jobs: dict[str, JobView] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._logs: dict[str, list[str]] = {}
        self._closed = False

    def submit(
        self,
        kind: JobKind,
        operation: Callable[[], Awaitable[JobResult | None]],
    ) -> JobView:
        """Admit one operation and return its execution handle immediately."""
        if self._closed:
            message = "扩展操作正在关闭，暂不接纳新的变更"
            raise ExtensionError(message)
        job_id = uuid4().hex
        job = JobView(id=job_id, kind=kind, status="running")
        self._jobs[job_id] = job
        self._logs[job_id] = []
        task = asyncio.create_task(self._run(job_id, operation))
        self._tasks[job_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job_id, None))
        return job

    def get(self, job_id: str) -> JobView:
        """Read one job without replaying its effects."""
        job = self._jobs.get(job_id)
        if job is None:
            message = "扩展任务不存在或已被进程重启清理"
            raise ExtensionError(message)
        return job

    def logs(self, job_id: str) -> tuple[str, ...]:
        """Read the bounded execution messages for one job."""
        self.get(job_id)
        return tuple(self._logs.get(job_id, ()))

    def attention(self) -> tuple[JobView, ...]:
        """Return failed or partial jobs that still need an operator decision."""
        return tuple(
            job for job in self._jobs.values() if job.status in {"partial", "failed"}
        )

    def cancel(self, job_id: str) -> JobView:
        """Request cancellation without pretending the environment rolled back."""
        job = self.get(job_id)
        task = self._tasks.get(job_id)
        if task is not None and not task.done():
            task.cancel()
        return job

    async def close(self) -> None:
        """Stop accepting work and settle owned tasks before native shutdown."""
        self._closed = True
        tasks = tuple(task for task in self._tasks.values() if not task.done())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(
        self,
        job_id: str,
        operation: Callable[[], Awaitable[JobResult | None]],
    ) -> None:
        """Execute one job and replace its handle with a final observation."""
        self._logs[job_id].append("started")
        try:
            result = await operation()
        except asyncio.CancelledError:
            self._finish(job_id, "cancelled", message="任务已取消")
            raise
        except Exception as exc:  # noqa: BLE001 - job boundary reports every failure.
            self._finish(job_id, "failed", error=str(exc) or type(exc).__name__)
        else:
            status = _status(result)
            self._finish(job_id, status, result=result)
        finally:
            self._logs[job_id].append("finished")
            self._prune_settled()

    def _prune_settled(self) -> None:
        """Drop the oldest ordinary settlements while preserving attention order."""
        settled = [
            job_id for job_id, job in self._jobs.items() if job.status in _EVICTABLE
        ]
        for job_id in settled[:-_SETTLED_LIMIT]:
            del self._jobs[job_id]
            self._logs.pop(job_id, None)

    def _finish(
        self,
        job_id: str,
        status: JobStatus,
        *,
        result: JobResult | None = None,
        message: str | None = None,
        error: str | None = None,
    ) -> None:
        """Commit one final job observation."""
        job = self._jobs[job_id]
        self._jobs[job_id] = job.model_copy(
            update={
                "status": status,
                "result": result,
                "message": message,
                "error": error,
            }
        )


def _status(result: JobResult | None) -> JobStatus:
    """Derive the job status from owner-stage outcomes."""
    if result is None:
        return "succeeded"
    stages = result.stages
    if stages.environment.status == "failed":
        return "failed"
    if stages.entries.status == "failed" or stages.config.status == "failed":
        return "partial"
    return "succeeded"
