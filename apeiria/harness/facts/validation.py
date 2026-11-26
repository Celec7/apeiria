"""Recheck durable Run sources at each execution boundary."""

from apeiria.harness.facts.runs import Runs
from apeiria.harness.types import ExecutionError, Run
from apeiria.messaging import MessageRef, MessageService


def trigger_sources(run: Run) -> tuple[MessageRef, ...]:
    """Return persisted authorization references for messages and scheduled work."""
    values = {reference.id: reference for reference in run.inputs}
    values.update({task.source.id: task.source for task in run.tasks})
    return tuple(values[key] for key in sorted(values))


async def validate(
    runs: Runs,
    messages: MessageService,
    run: Run,
    context_sources: tuple[MessageRef, ...] = (),
) -> int | None:
    """Recheck sources and return the sequence-latest persisted timestamp."""
    current = await runs.get(run.id)
    if current is None or current.status != "running":
        raise ExecutionError("stale", "执行已经结束，不能继续调用")
    checked: set[int] = set()
    latest_seq = -1
    latest_activity_ms = None
    for reference in (*trigger_sources(run), *context_sources):
        if reference.id in checked:
            continue
        checked.add(reference.id)
        message = await messages.resolve(reference)
        if reference.seq > latest_seq:
            latest_seq = reference.seq
            latest_activity_ms = (
                message.sent_at_ms
                if message.sent_at_ms is not None
                else message.created_at_ms
            )
    for reference in run.interactions:
        interaction = await messages.resolve_interaction(reference)
        latest_activity_ms = max(
            latest_activity_ms or 0,
            interaction.occurred_at_ms or interaction.created_at_ms,
        )
    return latest_activity_ms
