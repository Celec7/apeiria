"""Run bounded model attempts and settle their logical call facts."""

import asyncio
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import SQLAlchemyError

from apeiria.db import DatabaseError
from apeiria.models.config import ModelSettings
from apeiria.models.generation.identity import with_model_output_limit
from apeiria.models.ledger.records import AttemptStart, Records, Status
from apeiria.models.pricing.book import PriceBook, estimate_cost
from apeiria.models.runtime.collaborators import ClientRegistry, ModelBinding
from apeiria.models.types import (
    GenerationDelta,
    GenerationRequest,
    GenerationResult,
    ModelCancelled,
    ModelError,
    RecordError,
    Usage,
)


@dataclass(frozen=True, slots=True)
class ActiveAttempt:
    """Bind a persisted attempt's time to the selected immutable price source."""

    record: AttemptStart
    price: PriceBook | None


class GenerationRunner:
    """Own one logical call's attempts, settlement and delivered result."""

    def __init__(self, records: Records, clients: ClientRegistry) -> None:
        """Bind the model ledger and resolved client registry."""
        self._records = records
        self._clients = clients

    async def events(  # noqa: C901 - distinct settlement and cancellation outcomes.
        self, request: GenerationRequest, settings: ModelSettings
    ) -> AsyncGenerator[GenerationDelta | GenerationResult]:
        """Settle the logical call separately from its actual supplier attempts."""
        binding = self._clients.resolve(request, settings)
        request = _bind(request, binding)
        try:
            call_id = await self._records.begin(
                request, binding.model_id, binding.config_hash
            )
        except SQLAlchemyError, DatabaseError:
            reason = "模型调用意图无法保存，未向供应商发起请求"
            raise ModelError("record_unavailable", reason) from None
        result = None
        events = self._attempts(request, call_id, binding)
        try:
            try:
                async with asyncio.timeout(request.timeout):
                    async for event in events:
                        if isinstance(event, GenerationResult):
                            result = event
                        else:
                            yield event
            finally:
                await events.aclose()
            assert result is not None
            await self._settle(call_id, None, result.finish, result=result)
        except GeneratorExit:
            await self._settle(call_id, None, "cancelled", error_code="cancelled")
            raise
        except asyncio.CancelledError:
            await self._settle(call_id, None, "cancelled", error_code="cancelled")
            raise ModelCancelled(call_id) from None
        except RecordError:
            raise
        except SQLAlchemyError, DatabaseError:
            raise RecordError(call_id) from None
        except (ModelError, TimeoutError) as exc:
            code = exc.code if isinstance(exc, ModelError) else "deadline"
            await self._settle(call_id, None, "failed", error_code=code)
            if isinstance(exc, ModelError):
                exc.call_id = call_id
                raise
            reason = "模型调用达到整次期限，未自动重发"
            raise ModelError(code, reason, call_id=call_id) from None
        except Exception:
            await self._settle(call_id, None, "failed", error_code="internal")
            raise

        yield result

    async def _attempts(
        self,
        request: GenerationRequest,
        call_id: str,
        binding: ModelBinding,
    ) -> AsyncGenerator[GenerationDelta | GenerationResult]:
        """Retry only explicit temporary rejections before any output is emitted."""
        from apeiria.models.protocols.errors import RateLimitedError

        spent_waiting = 0.0
        deadline = time.monotonic() + request.timeout
        emitted = False
        for number in range(binding.retries + 1):
            events = self._attempt(request, call_id, binding, number + 1)
            try:
                try:
                    async for event in events:
                        emitted = True
                        yield event
                finally:
                    await events.aclose()
            except RateLimitedError as exc:
                wait = max(exc.wait or 0, 2**number)
                if (
                    emitted
                    or number == binding.retries
                    or spent_waiting + wait > binding.retry_wait
                    or wait >= deadline - time.monotonic()
                ):
                    raise
                spent_waiting += wait
                await asyncio.sleep(wait)
            else:
                return

    async def _attempt(
        self,
        request: GenerationRequest,
        call_id: str,
        binding: ModelBinding,
        number: int,
    ) -> AsyncGenerator[GenerationDelta | GenerationResult]:
        """Keep an attempt's result durable before delivering its assembled output."""
        attempt = ActiveAttempt(
            await self._records.attempt(call_id, number), binding.price
        )
        result = None
        upstream = binding.client.stream(request, binding.model_id, call_id)
        try:
            try:
                async for event in upstream:
                    if isinstance(event, GenerationResult):
                        result = event
                    else:
                        yield event
            finally:
                await upstream.aclose()
            assert result is not None
            await self._settle(call_id, attempt, result.finish, result=result)
        except GeneratorExit, asyncio.CancelledError:
            await self._settle(
                call_id,
                attempt,
                "cancelled",
                error_code="cancelled",
            )
            raise
        except RecordError:
            raise
        except ModelError as exc:
            await self._settle(call_id, attempt, "failed", error_code=exc.code)
            raise
        except Exception:
            await self._settle(call_id, attempt, "failed", error_code="internal")
            raise

        yield result

    async def _settle(
        self,
        call_id: str,
        attempt: ActiveAttempt | None,
        status: Status,
        *,
        result: GenerationResult | None = None,
        error_code: str | None = None,
    ) -> None:
        """Save only safe summary facts, preserving assembled output on failure."""
        try:
            await self._records.settle(
                attempt.record.id if attempt else call_id,
                status,
                attempt=attempt is not None,
                usage=result.usage if result else Usage(),
                error_code=error_code,
                request_id=result.request_id if result and attempt else None,
                cost=(
                    estimate_cost(
                        attempt.price,
                        result.usage if result else Usage(),
                        at=datetime.fromtimestamp(
                            attempt.record.started_at_ms / 1000, UTC
                        ),
                    )
                    if attempt
                    else None
                ),
            )
        except SQLAlchemyError, DatabaseError:
            raise RecordError(call_id, result) from None


def _bind(request: GenerationRequest, binding: ModelBinding) -> GenerationRequest:
    """Attach the resolved compatibility snapshot and provider options."""
    options = dict(binding.provider_options or {})
    options.update(request.provider_options)
    if (
        request.reasoning_level is not None
        and binding.thinking_level_map is not None
        and request.reasoning_level in binding.thinking_level_map
    ):
        mapped = binding.thinking_level_map[request.reasoning_level]
        if mapped is not None:
            options.setdefault("reasoning", mapped)
    request = with_model_output_limit(request, binding.max_output_tokens)
    return request.model_copy(
        update={"compat": binding.compat, "provider_options": options}
    )
