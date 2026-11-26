"""Expose persisted IM input admission and run facts without a parallel runtime."""

from importlib import import_module
from typing import TYPE_CHECKING

from apeiria.harness.accessors import get_harness, get_inspection
from apeiria.harness.ports import (
    AgentAdmission,
    AgentControl,
    AgentInspection,
    AgentStatus,
    AgentSurface,
    AttentionAdmin,
    PersonaAdmin,
    ScheduledTasks,
)
from apeiria.harness.types import (
    AIEvent,
    AssessmentOutcome,
    AttentionConfiguration,
    AttentionConfigured,
    AttentionConflictError,
    AttentionOverride,
    AttentionPolicy,
    AttentionStarted,
    ChannelState,
    ContextChanged,
    ContextCompacted,
    ExecutionError,
    HarnessError,
    Input,
    InputAccepted,
    InputCue,
    InputsAssessed,
    InputsInvalidated,
    InputsStopped,
    InteractionAccepted,
    InteractionInput,
    JudgmentObserved,
    JudgmentRequested,
    Opportunity,
    Persona,
    PersonaAmbiguousError,
    PersonaBinding,
    PersonaChangedError,
    PersonaConflictError,
    PersonaDraft,
    PersonaSelection,
    PersonaState,
    PreparationChangedError,
    Run,
    RunContext,
    RunEnded,
    RunStarted,
    RunSteered,
    ScheduledTask,
    Settings,
    StepStarted,
    ToolInfo,
)

if TYPE_CHECKING:
    from apeiria.harness.attention.judgments import JudgmentReport
    from apeiria.harness.attention.participation import PreparedJudgment
    from apeiria.harness.execution.runner import Delivery
    from apeiria.harness.facts.observations import (
        DailyObservation,
        DailyObservationFilters,
        ReplyFailure,
        RunObservation,
    )
    from apeiria.harness.facts.run_material_view import RunMaterialChunk
    from apeiria.harness.facts.run_trace import RunTraceEvent, RunTracePage

__all__ = [
    "AIEvent",
    "AgentAdmission",
    "AgentControl",
    "AgentInspection",
    "AgentStatus",
    "AgentSurface",
    "AssessmentOutcome",
    "AttentionAdmin",
    "AttentionConfiguration",
    "AttentionConfigured",
    "AttentionConflictError",
    "AttentionOverride",
    "AttentionPolicy",
    "AttentionStarted",
    "ChannelState",
    "ContextChanged",
    "ContextCompacted",
    "ContextSnapshot",
    "ContextTurn",
    "DailyObservation",
    "DailyObservationFilters",
    "Delivery",
    "ExecutionError",
    "HarnessError",
    "Input",
    "InputAccepted",
    "InputCue",
    "InputsAssessed",
    "InputsInvalidated",
    "InputsStopped",
    "InteractionAccepted",
    "InteractionInput",
    "JudgmentObserved",
    "JudgmentReport",
    "JudgmentRequested",
    "Opportunity",
    "Persona",
    "PersonaAdmin",
    "PersonaAmbiguousError",
    "PersonaBinding",
    "PersonaChangedError",
    "PersonaConflictError",
    "PersonaDraft",
    "PersonaSelection",
    "PersonaState",
    "PreparationChangedError",
    "PreparedJudgment",
    "ReplyFailure",
    "Run",
    "RunContext",
    "RunEnded",
    "RunMaterialChunk",
    "RunObservation",
    "RunStarted",
    "RunSteered",
    "RunTraceEvent",
    "RunTracePage",
    "ScheduledTask",
    "ScheduledTasks",
    "Settings",
    "StepStarted",
    "ToolInfo",
    "get_harness",
    "get_inspection",
]

_LAZY = {
    "ContextSnapshot": "apeiria.harness.types",
    "ContextTurn": "apeiria.harness.types",
    "DailyObservation": "apeiria.harness.facts.observations",
    "DailyObservationFilters": "apeiria.harness.facts.observations",
    "Delivery": "apeiria.harness.execution.runner",
    "JudgmentReport": "apeiria.harness.attention.judgments",
    "PreparedJudgment": "apeiria.harness.attention.participation",
    "RunMaterialChunk": "apeiria.harness.facts.run_material_view",
    "ReplyFailure": "apeiria.harness.facts.observations",
    "RunObservation": "apeiria.harness.facts.observations",
    "RunTraceEvent": "apeiria.harness.facts.run_trace",
    "RunTracePage": "apeiria.harness.facts.run_trace",
}


def __getattr__(name: str) -> object:
    """Load a runtime export on first access while retaining its identity."""
    module = _LAZY.get(name)
    if module is None:
        message = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(message)
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value
