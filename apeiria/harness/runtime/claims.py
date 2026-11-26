"""Capture persona and context state while claiming durable channel work."""

import asyncio
from contextvars import Context
from typing import TYPE_CHECKING
from uuid import uuid4

from apeiria.harness.context.contexts import run_context
from apeiria.harness.types import (
    ContextSnapshot,
    HarnessError,
    Persona,
    PersonaBinding,
    PreparationChangedError,
    Run,
    ScheduledTask,
)
from apeiria.lifecycle import drain

if TYPE_CHECKING:
    from apeiria.harness.runtime.service import Harness


async def persona_snapshot(
    harness: Harness, snapshot: ContextSnapshot | None
) -> tuple[Persona | None, PersonaBinding | None]:
    """Capture instructions and their selection provenance for atomic validation."""
    if harness.runtime.personas is None:
        return None, None
    if snapshot is not None and snapshot.persona_id is not None:
        definition = await harness.runtime.personas.get(snapshot.persona_id)
        if definition is None:
            raise HarnessError("当前会话绑定的人格不存在")
        default_revision = None
    else:
        selection = await harness.runtime.personas.default_selection()
        definition = selection.persona
        default_revision = selection.revision
    return definition, PersonaBinding(
        persona=definition.id,
        body_version=definition.body_version,
        binding=snapshot.persona_id if snapshot else None,
        default_revision=default_revision,
    )


async def claim(  # noqa: C901, PLR0912 - bind task refs around the Run claim.
    harness: Harness,
    channel_id: int,
    tasks: tuple[ScheduledTask, ...] = (),
) -> tuple[Run | None, Persona | None, ContextSnapshot | None]:
    """Capture a persona and retry only preparations invalidated before claim."""
    identity = uuid4().hex if tasks else None
    if tasks and harness.runtime.agent_tasks is None:
        raise HarnessError("Harness 未绑定定时任务能力")  # noqa: TRY003
    while not harness.closing:
        snapshot = (
            await harness.runtime.contexts.ensure_mode(
                channel_id, harness.runtime.settings.context_mode
            )
            if harness.runtime.contexts
            else None
        )
        persona, binding = await persona_snapshot(harness, snapshot)
        claim_context = run_context(snapshot, persona, binding)
        if harness.closing:
            break
        bound = False
        try:
            if tasks:
                assert harness.runtime.agent_tasks is not None and identity is not None
                bound = await harness.runtime.agent_tasks.bind(identity, tasks)
                if not bound:
                    await harness.runtime.agent_tasks.release(tasks)
                    return None, None, None
            if tasks:
                run = await harness.runtime.runs.claim(
                    channel_id,
                    claim_context,
                    tasks=tasks,
                    run_id=identity,
                    include_inputs=False,
                    include_interactions=False,
                )
            else:
                run = await harness.runtime.runs.claim(channel_id, claim_context)
        except PreparationChangedError:
            if bound and identity is not None:
                await unbind_unstarted(harness, identity, tasks)
                return None, None, None
            continue
        except BaseException:
            if bound and identity is not None:
                await asyncio.shield(unbind_unstarted(harness, identity, tasks))
            raise
        else:
            if run is None and bound and identity is not None:
                await unbind_unstarted(harness, identity, tasks)
            return run, persona, snapshot
    return None, None, None


async def unbind_unstarted(
    harness: Harness, identity: str, tasks: tuple[ScheduledTask, ...]
) -> None:
    """Release only task references absent from the committed Run projection."""
    if harness.runtime.agent_tasks is None or not tasks:
        return
    run = await harness.runtime.runs.get(identity)
    attached = {task.id for task in run.tasks} if run is not None else set()
    await harness.runtime.agent_tasks.unbind(
        identity, tuple(task for task in tasks if task.id not in attached)
    )


async def claim_owned(
    harness: Harness,
    channel_id: int,
    tasks: tuple[ScheduledTask, ...] = (),
) -> tuple[Run | None, Persona | None, ContextSnapshot | None]:
    """Finish a durable claim before cancellation settles its owned Run."""
    claim_task = asyncio.create_task(
        claim(harness, channel_id, tasks), context=Context()
    )
    try:
        return await asyncio.shield(claim_task)
    except asyncio.CancelledError:
        run, _, _ = await drain(claim_task)
        if run is not None:
            cleanup = asyncio.create_task(cancel(harness, run), context=Context())
            await drain(cleanup)
        raise


async def cancel(harness: Harness, run: Run) -> None:
    """Settle an interrupted worker without repeating already-started effects."""
    await harness.runtime.runner.background_tasks.cancel_run(run.id)
    current = await harness.runtime.runs.get(run.id)
    if current is not None and current.status == "running":
        current = await harness.runtime.runs.finish(
            run.id,
            "cancelled",
            error_code="cancelled",
            error_message="本轮执行已取消",
        )
    if (
        harness.runtime.agent_tasks is not None
        and current is not None
        and current.status
        in {"finished", "silent", "failed", "cancelled", "interrupted"}
    ):
        await harness.runtime.agent_tasks.settle_run(run.id, current.status)
