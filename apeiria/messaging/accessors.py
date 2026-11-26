"""Resolve the application-bound message service without constructing an owner."""

from dataclasses import dataclass

from apeiria.messaging.ports import MessageService
from apeiria.messaging.types import MessageError

__all__ = ["bind", "get_messages", "unbind"]


@dataclass(slots=True)
class _Binding:
    """Hold the service installed once by the assembly root."""

    messages: MessageService | None = None


_binding = _Binding()


def bind(messages: MessageService) -> None:
    """Install the message fact owner chosen by the assembly root."""
    _binding.messages = messages


def unbind() -> None:
    """Drop the process binding before the bound owner is disposed."""
    _binding.messages = None


def get_messages() -> MessageService:
    """Return the native application's explicitly bound message fact owner.

    This accessor does not construct a service, open storage or grant permission
    to consume messages. Callers must resolve references and check their scope.
    """
    if _binding.messages is not None:
        return _binding.messages
    reason = "当前 NoneBot 应用未绑定 Messaging 服务"
    raise MessageError(reason)
