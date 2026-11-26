"""Run owned subprocesses and settle their process groups before returning."""

import asyncio
import codecs
import os
import signal
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from subprocess import CompletedProcess

from apeiria.lifecycle import drain

CAPTURE_LIMIT = 8 * 1024 * 1024


class OutputLimitError(RuntimeError):
    """Reject one output stream that exceeds its bounded capture budget."""


class ProcessTimeoutError(TimeoutError):
    """Report an owned command that exceeded its caller-provided deadline."""


async def run(  # noqa: PLR0913 - explicit process controls.
    arguments: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str | None] | None = None,
    pass_fds: Sequence[int] = (),
    output: Callable[[str, str], None] | None = None,
    capture_stdout: bool = True,
    capture_stderr: bool = True,
    timeout: float | None = None,  # noqa: ASYNC109 - enforced with asyncio.timeout.
    capture_limit: int = CAPTURE_LIMIT,
) -> CompletedProcess[str]:
    """Capture a command and stop its process group when execution is interrupted.

    Args:
        arguments: Explicit argument vector without shell evaluation.
        cwd: Working directory owned by the caller.
        env: Overrides after removing inherited uv paths; None removes a variable.
        pass_fds: Owned descriptors kept open by the command, such as a writer lock.
        output: Optional observer receiving decoded stream name and text chunks.
        capture_stdout: Whether to retain stdout in the completed result.
        capture_stderr: Whether to retain stderr in the completed result.
        timeout: Optional deadline that terminates the process group on expiry.
        capture_limit: Maximum bytes per stream before capture fails the command.

    Returns:
        The command result with selected streams captured separately.
    """
    environment = os.environ.copy()
    for key in (
        "VIRTUAL_ENV",
        "UV_PROJECT_ENVIRONMENT",
        "UV_WORKING_DIR",
        "UV_PROJECT",
    ):
        environment.pop(key, None)
    for key, value in (env or {}).items():
        if value is None:
            environment.pop(key, None)
        else:
            environment[key] = value
    creation = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *arguments,
            cwd=cwd,
            env=environment,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            pass_fds=pass_fds,
        )
    )
    try:
        process = await asyncio.shield(creation)
    except asyncio.CancelledError:
        process = await drain(creation)
        await drain(asyncio.create_task(_stop(process)))
        await drain(asyncio.create_task(_discard(process)))
        raise
    capture = asyncio.create_task(
        _capture(
            process,
            output,
            capture_stdout=capture_stdout,
            capture_stderr=capture_stderr,
            limit=capture_limit,
        )
    )
    try:
        async with asyncio.timeout(timeout):
            captured, errors = await asyncio.shield(capture)
    except TimeoutError as exc:
        await _settle(process, capture)
        raise ProcessTimeoutError(  # noqa: TRY003 - caller sees the deadline value.
            f"命令在 {timeout} 秒内未结束，已终止进程组"
        ) from exc
    except asyncio.CancelledError:
        await _settle(process, capture)
        raise
    except BaseException:
        await _settle(process, capture)
        raise
    return CompletedProcess(
        list(arguments),
        process.returncode or 0,
        captured.decode(errors="replace"),
        errors.decode(errors="replace"),
    )


async def _settle(
    process: asyncio.subprocess.Process, capture: asyncio.Task[tuple[bytes, bytes]]
) -> None:
    """Stop the group and finish draining after a failed or interrupted wait."""
    await drain(asyncio.create_task(_stop(process)))
    with suppress(Exception):
        await drain(capture)


async def _discard(process: asyncio.subprocess.Process) -> None:
    """Drain both pipes without retention once the group has been stopped."""

    async def sink(stream: asyncio.StreamReader | None) -> None:
        assert stream is not None
        while await stream.read(8192):
            pass

    async with asyncio.TaskGroup() as readers:
        for stream in (process.stdout, process.stderr):
            readers.create_task(sink(stream))


async def _capture(  # noqa: C901 - both stream outcomes share one bound.
    process: asyncio.subprocess.Process,
    output: Callable[[str, str], None] | None,
    *,
    capture_stdout: bool,
    capture_stderr: bool,
    limit: int,
) -> tuple[bytes, bytes]:
    """Drain both pipes concurrently and enforce the per-stream capture bound."""
    if output is None:

        def discard(_stream: str, _text: str) -> None:
            """Accept streamed data without retaining it."""

        output = discard

    async def drain(
        stream: asyncio.StreamReader | None, name: str, *, capture: bool
    ) -> bytes:
        """Read bounded chunks while retaining only explicitly requested output."""
        assert stream is not None
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        chunks = [] if capture else None
        total = 0
        while chunk := await stream.read(8192):
            total += len(chunk)
            if total > limit:
                reason = f"{name} 超过 {limit} 字节捕获上限，已终止进程组"
                raise OutputLimitError(reason)
            if chunks is not None:
                chunks.append(chunk)
            text = decoder.decode(chunk)
            if text:
                output(name, text)
        tail = decoder.decode(b"", final=True)
        if tail:
            output(name, tail)
        return b"".join(chunks) if chunks is not None else b""

    readers = [
        asyncio.create_task(drain(process.stdout, "stdout", capture=capture_stdout)),
        asyncio.create_task(drain(process.stderr, "stderr", capture=capture_stderr)),
    ]
    try:
        await asyncio.gather(*readers)
    except BaseException:
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        raise
    await process.wait()
    return readers[0].result(), readers[1].result()


async def _stop(process: asyncio.subprocess.Process) -> None:
    """Stop the owned process group, including descendants that outlive the parent."""
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(process.wait(), timeout=2)
    except TimeoutError:
        pass
    finally:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    await process.wait()
