"""Describe task scheduling and background task result arguments and outputs."""

from typing import Literal

from pydantic import Field

from apeiria.harness.tasks.agent import AgentTaskView
from apeiria.harness.types import Value


class ScheduleAgentTask(Value):
    """Describe one explicit-offset time and user-authorized instruction."""

    due_at: str = Field(min_length=1, max_length=64)
    instruction: str = Field(min_length=1, max_length=2000)


class CancelAgentTask(Value):
    """Select one exact task identity for creator-scoped cancellation."""

    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class ListAgentTasks(Value):
    """List the current creator's pending scheduled tasks."""


class WaitToolTask(Value):
    """Choose one owned background task and a bounded wait interval."""

    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    timeout: float = Field(default=30, gt=0, le=300)


class ReadToolTaskResult(Value):
    """Select one bounded range from a completed task result."""

    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    start: int = Field(default=0, ge=0)
    length: int = Field(default=2048, ge=1, le=4096)


class CancelToolTask(Value):
    """Select one exact background task owned by the current Run."""

    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class TaskWaitResult(Value):
    """Report one bounded background wait state."""

    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    state: Literal["completed", "running"]


class TaskCancelResult(Value):
    """Report whether an owned background task was stopped."""

    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    cancelled: bool


class TaskCancellation(Value):
    """Report whether a scheduled agent task was cancelled."""

    cancelled: bool


class ScheduledTaskList(Value):
    """Return the current creator's bounded pending scheduled tasks."""

    items: tuple[AgentTaskView, ...]
