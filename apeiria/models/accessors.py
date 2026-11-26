"""Resolve the application-bound model capability without constructing a service."""

from dataclasses import dataclass

from apeiria.models.ports import ModelService
from apeiria.models.types import ModelError

__all__ = ["bind", "get_models", "unbind"]


@dataclass(slots=True)
class _Binding:
    """Hold the capability installed once by the assembly root."""

    models: ModelService | None = None


_binding = _Binding()


def bind(models: ModelService) -> None:
    """Install the model capability chosen by the assembly root."""
    _binding.models = models


def unbind() -> None:
    """Drop the process binding before the bound owner is disposed."""
    _binding.models = None


def get_models() -> ModelService:
    """Return the explicitly bound capability from the native application.

    This accessor neither enables model calls nor constructs a second service.
    Independent consumers may instead receive a ModelService explicitly.
    """
    if _binding.models is not None:
        return _binding.models
    message = "当前 NoneBot 应用未绑定 Models 服务"
    raise ModelError("unavailable", message)
