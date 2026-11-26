"""Resolve the application-bound reminder service."""

from dataclasses import dataclass

from apeiria.reminders.types import ReminderCommands, ReminderError, ReminderService

__all__ = ["bind", "get_reminder_service", "get_reminders", "unbind"]


@dataclass(slots=True)
class _Binding:
    """Hold the service installed once by the assembly root."""

    service: ReminderService | None = None


_binding = _Binding()


def bind(service: ReminderService) -> None:
    """Install the reminder owner chosen by the assembly root."""
    _binding.service = service


def unbind() -> None:
    """Drop the process binding before the bound owner is disposed."""
    _binding.service = None


def get_reminders() -> ReminderCommands:
    """Return only the reminder commands exposed to native handlers."""
    return _service()


def get_reminder_service() -> ReminderService:
    """Return the reminder scheduling lifecycle for the native driver boundary."""
    return _service()


def _service() -> ReminderService:
    """Return the assembled reminder owner or reject unbound native use."""
    if _binding.service is not None:
        return _binding.service
    raise ReminderError("当前 NoneBot 应用未绑定提醒服务。")  # noqa: TRY003
