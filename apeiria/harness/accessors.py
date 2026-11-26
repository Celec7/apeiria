"""Resolve the application-bound agent control plane and read plane."""

from dataclasses import dataclass

from apeiria.harness.ports import AgentInspection, AgentSurface
from apeiria.harness.types import HarnessError

__all__ = ["bind", "get_harness", "get_inspection", "unbind"]


@dataclass(slots=True)
class _Binding:
    """Hold the planes installed once by the assembly root."""

    surface: AgentSurface | None = None
    inspection: AgentInspection | None = None


_binding = _Binding()


def bind(surface: AgentSurface, inspection: AgentInspection) -> None:
    """Install the control and read planes chosen by the assembly root."""
    _binding.surface = surface
    _binding.inspection = inspection


def unbind() -> None:
    """Drop the process binding before the bound owners are disposed."""
    _binding.surface = None
    _binding.inspection = None


def get_harness() -> AgentSurface:
    """Return the native application's explicitly bound agent control plane.

    This accessor neither enables the agent nor constructs a second runtime.
    """
    if _binding.surface is not None:
        return _binding.surface
    reason = "当前 NoneBot 应用未绑定 Harness"
    raise HarnessError(reason)


def get_inspection() -> AgentInspection:
    """Return the process-owned execution read plane without control capabilities."""
    if _binding.inspection is not None:
        return _binding.inspection
    reason = "当前 NoneBot 应用未绑定 Harness 执行检查"
    raise HarnessError(reason)
