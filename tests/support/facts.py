"""Build the fact roles shared by Harness tests."""

from dataclasses import dataclass

from apeiria.db import DbWriteGate
from apeiria.harness.facts.actions import ActionFacts
from apeiria.harness.facts.appender import append_fact
from apeiria.harness.facts.content import ContentReads
from apeiria.harness.facts.eventlog import Events
from apeiria.harness.facts.materials import Materials
from apeiria.harness.facts.steps import StepFacts
from apeiria.harness.facts.tasks import ToolTaskFacts

__all__ = ["Facts", "facts"]


@dataclass(frozen=True, slots=True)
class Facts:
    """Bind the fact roles that share one write gate."""

    events: Events
    materials: Materials
    content: ContentReads
    steps: StepFacts
    tasks: ToolTaskFacts
    actions: ActionFacts


def facts(gate: DbWriteGate) -> Facts:
    """Construct one consistent set of roles over the supplied gate."""
    events = Events(gate)
    materials = Materials(gate)
    content = ContentReads(gate, events, materials)
    return Facts(
        events=events,
        materials=materials,
        content=content,
        steps=StepFacts(gate, append_fact),
        tasks=ToolTaskFacts(gate, append_fact, materials),
        actions=ActionFacts(gate, append_fact),
    )
