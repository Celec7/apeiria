"""Capture the owner set assembled once per process for the Harness runtime."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apeiria.harness.attention.participation import Participation
    from apeiria.harness.attention.service import Attention
    from apeiria.harness.context.contexts import Contexts
    from apeiria.harness.execution.runner import Runner
    from apeiria.harness.facts.runs import Runs
    from apeiria.harness.personas.service import Personas
    from apeiria.harness.tasks.agent import AgentTasks
    from apeiria.harness.tools.definitions import Tools
    from apeiria.harness.types import Settings
    from apeiria.memory.maintenance import MemoryMaintenance


@dataclass(frozen=True, slots=True)
class Runtime:
    """Hold the immutable owners and settings captured at application assembly."""

    settings: Settings
    runs: Runs
    runner: Runner
    owners: Callable[[], Collection[str]] = tuple
    personas: Personas | None = None
    contexts: Contexts | None = None
    tools: Tools | None = None
    attention: Attention | None = None
    participation: Participation | None = None
    memory_maintenance: MemoryMaintenance | None = None
    agent_tasks: AgentTasks | None = None
