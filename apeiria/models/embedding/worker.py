"""Own a cancellable subprocess boundary for optional local text embeddings."""

import asyncio
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

from apeiria.models.embedding.catalog import format_embedding_inputs
from apeiria.models.types import EmbeddingData, ModelError

_MAX_WORKER_LINE = 8 * 1024 * 1024
_MAX_DIMENSIONS = 8192


class LocalEmbeddingWorker:
    """Load one prepared FastEmbed model in a process owned by Models."""

    def __init__(self, cache_dir: Path) -> None:
        """Bind an instance cache without starting a process or importing FastEmbed."""
        self._cache_dir = cache_dir
        self._process: asyncio.subprocess.Process | None = None
        self._model: str | None = None
        self._dimensions: int | None = None
        self._version = "unknown"
        self._lock = asyncio.Lock()

    async def prepare(self, model: str) -> tuple[int, str]:
        """Explicitly download and validate one supported model in the worker."""
        async with self._lock:
            process = await self._ensure_process()
            if self._model == model:
                assert self._dimensions is not None
                response = {"dimensions": self._dimensions, "version": self._version}
            else:
                try:
                    response = await self._request(
                        process, {"op": "prepare", "model": model}
                    )
                except asyncio.CancelledError:
                    await self._terminate()
                    raise
                self._model = model
                self._dimensions = int(response["dimensions"])
                self._version = str(response["version"])
            return self._dimensions, self._version

    async def embed(
        self, model: str, inputs: tuple[str, ...], task: str, deadline: float
    ) -> tuple[EmbeddingData, str]:
        """Encode a batch offline, terminating the process if its caller cancels."""
        async with self._lock:
            process = await self._ensure_process()
            try:
                if self._model != model:
                    response = await self._request(
                        process, {"op": "load", "model": model}
                    )
                    self._model = model
                    self._dimensions = int(response["dimensions"])
                    self._version = str(response["version"])
                async with asyncio.timeout(deadline):
                    response = await self._request(
                        process,
                        {
                            "op": "embed",
                            "model": model,
                            "inputs": inputs,
                            "task": task,
                        },
                    )
            except asyncio.CancelledError, TimeoutError:
                await self._terminate()
                raise
            data = EmbeddingData(
                vectors=tuple(tuple(vector) for vector in response["vectors"]),
                dimensions=int(response["dimensions"]),
            )
            return data, self._version

    async def close(self) -> None:
        """Stop the worker and release its loaded model before Models closes."""
        async with self._lock:
            process = self._process
            if process is None:
                return
            if process.returncode is None:
                with contextlib.suppress(ModelError, TimeoutError, BrokenPipeError):
                    await asyncio.wait_for(
                        self._request(process, {"op": "close"}), timeout=2
                    )
                if process.stdin is not None:
                    process.stdin.close()
                try:
                    await asyncio.wait_for(process.wait(), timeout=2)
                except TimeoutError:
                    await self._terminate()
                else:
                    self._process = None
                    self._model = None
                    self._dimensions = None

    async def _ensure_process(self) -> asyncio.subprocess.Process:
        """Start the isolated worker only after an explicit calculation request."""
        process = self._process
        if process is not None and process.returncode is None:
            return process
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "apeiria.models.embedding.worker",
                str(self._cache_dir),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=_MAX_WORKER_LINE,
            )
        except OSError:
            message = "本地 Embedding 工作进程无法启动"
            raise ModelError("embedding_worker", message) from None
        self._process = process
        self._model = None
        return process

    async def _request(
        self, process: asyncio.subprocess.Process, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Exchange one bounded JSON message without exposing worker diagnostics."""
        if (
            process.stdin is None
            or process.stdout is None
            or process.returncode is not None
        ):
            message = "本地 Embedding 工作进程已退出"
            raise ModelError("embedding_worker", message)
        try:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            process.stdin.write((encoded + "\n").encode("utf-8"))
            await process.stdin.drain()
            line = await process.stdout.readline()
            response = json.loads(line)
        except (
            BrokenPipeError,
            ConnectionError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ):
            message = "本地 Embedding 工作进程响应无效"
            raise ModelError("embedding_worker", message) from None
        except ValueError:
            message = "本地 Embedding 工作进程响应超限"
            raise ModelError("embedding_worker", message) from None
        if not isinstance(response, dict) or response.get("ok") is not True:
            code = response.get("code") if isinstance(response, dict) else None
            safe_codes = {
                "dependency_missing",
                "model_unavailable",
                "prepare_failed",
                "inference_failed",
            }
            selected = (
                code
                if isinstance(code, str) and code in safe_codes
                else "embedding_worker"
            )
            messages = {
                "dependency_missing": "本地 Embedding 依赖未安装",
                "model_unavailable": "Embedding 模型文件未准备或不可用",
                "prepare_failed": "Embedding 模型准备或完整性检查失败",
                "inference_failed": "本地 Embedding 计算失败",
                "embedding_worker": "本地 Embedding 工作进程响应无效",
            }
            raise ModelError(selected, messages[selected])
        return response

    async def _terminate(self) -> None:
        """Force-stop an unresponsive process and clear its in-memory model state."""
        process = self._process
        self._process = None
        self._model = None
        if process is None or process.returncode is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except TimeoutError:
            process.kill()
            await process.wait()


def _worker(cache_dir: Path) -> None:  # noqa: C901, PLR0915 - command state lives in this child.
    """Serve local model commands while keeping library output off the protocol pipe."""
    import sys

    model_name: str | None = None
    model: Any = None
    version = "unknown"
    for line in sys.stdin:
        request: dict[str, Any] = {}
        try:
            request = json.loads(line)
            operation = request.get("op")
            if operation == "close":
                _respond({"ok": True})
                return
            selected_model = request.get("model")
            if not isinstance(selected_model, str):
                _respond({"ok": False, "code": "model_unavailable"})
                continue
            if operation in {"prepare", "load"} or selected_model != model_name:
                import importlib.metadata

                with contextlib.redirect_stdout(sys.stderr):
                    from fastembed import TextEmbedding

                    model = TextEmbedding(
                        model_name=selected_model,
                        cache_dir=str(cache_dir),
                        local_files_only=operation != "prepare",
                        threads=1,
                    )
                    version = importlib.metadata.version("fastembed")
                    probe = format_embedding_inputs(
                        selected_model, ["embedding readiness check"], "query"
                    )
                    sample = tuple(model.embed(probe))
                if len(sample) != 1:
                    _respond({"ok": False, "code": "prepare_failed"})
                    model = None
                    model_name = None
                    continue
                dimensions = len(sample[0])
                if dimensions < 1 or dimensions > _MAX_DIMENSIONS:
                    _respond({"ok": False, "code": "prepare_failed"})
                    model = None
                    model_name = None
                    continue
                model_name = selected_model
                if operation in {"prepare", "load"}:
                    _respond({"ok": True, "dimensions": dimensions, "version": version})
                    continue
            if operation != "embed" or model is None or model_name != selected_model:
                _respond({"ok": False, "code": "model_unavailable"})
                continue
            inputs = request.get("inputs")
            task = request.get("task")
            if not isinstance(inputs, list) or task not in {"query", "document"}:
                _respond({"ok": False, "code": "inference_failed"})
                continue
            with contextlib.redirect_stdout(sys.stderr):
                texts = format_embedding_inputs(selected_model, inputs, task)
                vectors = [vector.tolist() for vector in model.embed(texts)]
            _respond(
                {
                    "ok": True,
                    "dimensions": len(vectors[0]) if vectors else 0,
                    "vectors": vectors,
                }
            )
        except ImportError:
            _respond({"ok": False, "code": "dependency_missing"})
        except Exception:  # noqa: BLE001 - isolate native/library failures behind stable codes.
            operation = request.get("op") if isinstance(request, dict) else None
            code = "prepare_failed" if operation == "prepare" else "model_unavailable"
            if operation == "embed":
                code = "inference_failed"
            _respond({"ok": False, "code": code})


def _respond(value: dict[str, Any]) -> None:
    """Write one JSON response to stdout, reserved for the parent protocol."""
    import sys

    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    output = sys.stdout
    assert output is not None
    output.write(encoded.decode("utf-8") + "\n")
    output.flush()


if __name__ == "__main__":
    _worker(Path(sys.argv[1]))
