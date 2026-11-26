"""Track successful read signatures within one Run without repeating effects."""

import hashlib
import json
from collections.abc import Sequence
from typing import Literal

from apeiria.harness.types import BackgroundTaskResult, BatchResult, Invocation


def _signature(invocation: Invocation, source_ids: tuple[int, ...]) -> str:
    """Identify one normalized read against the exact accepted input revision."""
    value = {
        "owner": invocation.owner,
        "name": invocation.name,
        "version": invocation.version,
        "arguments": invocation.arguments,
        "sources": source_ids,
    }
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


class ReadTracker:
    """Own completed reads and correction history for one local execution loop."""

    def __init__(self) -> None:
        """Start without persisted or cross-Run duplicate state."""
        self._completed: set[str] = set()
        self._corrected: set[str] = set()
        self._background: dict[str, str] = {}

    def observe_background(self, tasks: Sequence[BackgroundTaskResult]) -> None:
        """Count successful task completion rather than its admission receipt."""
        self._completed.update(
            self._background[task.task_id]
            for task in tasks
            if task.status == "success" and task.task_id in self._background
        )

    def check(
        self, invocations: Sequence[Invocation], source_ids: tuple[int, ...]
    ) -> Literal["allow", "correct", "stop"]:
        """Request correction once before stopping an unchanged repeated read."""
        repeated = next(
            (
                _signature(invocation, source_ids)
                for invocation in invocations
                if invocation.effects == "read"
                and not invocation.repeatable
                and _signature(invocation, source_ids) in self._completed
            ),
            None,
        )
        if repeated is None:
            return "allow"
        if repeated in self._corrected:
            return "stop"
        self._corrected.add(repeated)
        return "correct"

    def observe(self, executed: BatchResult, source_ids: tuple[int, ...]) -> None:
        """Capture successful reads and retain background admission identities."""
        self._completed.update(
            _signature(item.invocation, source_ids)
            for item in executed.executions
            if item.started
            and item.output.business == "ok"
            and not item.output.unknown
            and item.invocation.effects == "read"
            and not item.invocation.repeatable
            and not item.invocation.background
        )
        for item in executed.executions:
            if (
                item.started
                and item.output.phase == "accepted"
                and item.invocation.background
                and item.invocation.effects == "read"
                and not item.invocation.repeatable
                and item.output.task_id is not None
            ):
                self._background[item.output.task_id] = _signature(
                    item.invocation, source_ids
                )
