"""Run owned attention judgment without blocking formal conversation input."""

import asyncio
from contextlib import suppress
from contextvars import Context
from typing import TYPE_CHECKING
from uuid import uuid4

from nonebot.log import logger

from apeiria.harness.runtime import claims
from apeiria.harness.types import (
    DEFAULT_PERSONA,
    JUDGMENT_FAIL_OPEN_CODES,
    HarnessError,
    InputsAssessed,
    Opportunity,
    PersonaChangedError,
    PreparationChangedError,
)
from apeiria.lifecycle import drain
from apeiria.messaging import MessageError
from apeiria.models import ModelError

if TYPE_CHECKING:
    from apeiria.harness.runtime.service import Harness


async def judge(harness: Harness, opportunity: Opportunity, persona: str) -> None:
    """Prepare and execute one fixed judgment without reusing its private reason."""
    assert harness.runtime.attention is not None
    if not harness.runtime.settings.judgment_enabled:
        await harness.runtime.attention.settle(
            opportunity, "proceed", code="judgment_disabled"
        )
        return
    assert (
        harness.runtime.participation is not None
        and harness.runtime.settings.model is not None
    )
    try:
        prepared = await harness.runtime.participation.prepare(
            opportunity,
            harness.runtime.settings.model,
            model=harness.runtime.settings.judgment_model,
            persona=persona,
            mode=harness.runtime.settings.context_mode,
        )
    except PersonaChangedError:
        await harness.runtime.attention.settle(
            opportunity, "superseded", code="persona_changed"
        )
        return
    except MessageError:
        await harness.runtime.attention.settle(
            opportunity, "failed", code="input_unavailable"
        )
        return
    except ModelError as exc:
        logger.warning(
            "Participation preparation model failed in channel {} ({}); "
            "fail-open policy will decide admission",
            opportunity.channel_id,
            exc.code,
        )
        await harness.runtime.attention.settle(
            opportunity,
            "proceed" if exc.code in JUDGMENT_FAIL_OPEN_CODES else "failed",
            code=exc.code,
        )
        return
    except Exception as exc:  # noqa: BLE001 - contain preparation, not model effects.
        logger.error(
            "Participation preparation failed in channel {} ({}); "
            "this batch will be settled without retry",
            opportunity.channel_id,
            type(exc).__name__,
        )
        await harness.runtime.attention.settle(
            opportunity, "failed", code="preparation_failed"
        )
        return
    try:
        await harness.runtime.participation.evaluate(opportunity, prepared)
    except PersonaChangedError:
        await harness.runtime.attention.settle(
            opportunity, "superseded", code="persona_changed"
        )
    except MessageError:
        logger.warning(
            "Participation sources changed in channel {}; no model request was issued",
            opportunity.channel_id,
        )
        await harness.runtime.attention.settle(
            opportunity, "failed", code="input_unavailable"
        )


async def attend(harness: Harness, channel_id: int, wake: asyncio.Event) -> None:
    """Run one owned attention phase while observing hints for direct upgrades."""
    if harness.runtime.attention is None:
        raise HarnessError("待处理的普通输入缺少关注入口")
    candidates = await harness.runtime.runs.pending(channel_id, ready=False, limit=16)
    interactions = await harness.runtime.runs.pending_interactions(
        channel_id, ready=False, limit=16
    )
    if not candidates and not interactions:
        return
    snapshot = (
        await harness.runtime.contexts.get(channel_id)
        if harness.runtime.contexts
        else None
    )
    definition, binding = await claims.persona_snapshot(harness, snapshot)
    persona = definition.body if definition else DEFAULT_PERSONA
    identity = uuid4().hex
    inputs = tuple(item.reference for item in candidates)
    interaction_refs = tuple(item.reference for item in interactions)
    generation = snapshot.generation if snapshot else 0
    try:
        opportunity = await harness.runtime.attention.begin(
            identity,
            inputs,
            generation,
            harness.runtime.settings.attention,
            persona=binding,
            interactions=interaction_refs,
        )
    except PreparationChangedError:
        return
    except MessageError:
        await harness.runtime.runs.assess(
            InputsAssessed(
                assessment_id=identity,
                inputs=inputs,
                interactions=interaction_refs,
                generation=generation,
                outcome="failed",
                code="input_unavailable",
            )
        )
        return
    if not isinstance(opportunity, Opportunity) or opportunity.outcome != "checking":
        return
    await await_judgment(harness, opportunity, persona, wake)


async def await_judgment(
    harness: Harness, opportunity: Opportunity, persona: str, wake: asyncio.Event
) -> None:
    """Own a judgment task through direct preemption and repeated cancellation."""
    assert harness.runtime.attention is not None
    channel_id = opportunity.channel_id
    task = asyncio.create_task(judge(harness, opportunity, persona), context=Context())
    try:
        while not task.done():
            wake.clear()
            if await harness.runtime.runs.pending(
                channel_id, ready=True, limit=1
            ) or await harness.runtime.runs.pending_interactions(
                channel_id, ready=True, limit=1
            ):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await drain(task)
                owner = asyncio.current_task()
                if owner is not None and owner.cancelling():
                    raise asyncio.CancelledError  # noqa: TRY301 - run owned cleanup.
                await harness.runtime.attention.settle(
                    opportunity, "superseded", code="formal_pending"
                )
                return
            waiter = asyncio.create_task(wake.wait(), context=Context())
            try:
                await asyncio.wait((task, waiter), return_when=asyncio.FIRST_COMPLETED)
            finally:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
        await task
    except asyncio.CancelledError:
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await drain(task)
        cleanup = asyncio.create_task(
            harness.runtime.attention.settle(
                opportunity, "interrupted", code="cancelled"
            ),
            context=Context(),
        )
        await drain(cleanup)
        raise
