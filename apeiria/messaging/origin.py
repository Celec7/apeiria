"""Attribute sends to an explicit producer or the current native Matcher."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from nonebot.matcher import current_matcher

from apeiria.messaging.types import Origin

_current: ContextVar[Origin | None] = ContextVar("apeiria_message_origin", default=None)
_internal: ContextVar[str | None] = ContextVar("apeiria_internal_input", default=None)


def current_origin() -> Origin:
    """Prefer explicit production facts, then a native plugin, otherwise unknown."""
    explicit = _current.get()
    if explicit is not None:
        return explicit
    try:
        matcher = current_matcher.get()
    except LookupError:
        reference = _internal.get()
        return Origin(kind="system", ref=reference) if reference else Origin()
    plugin = matcher.plugin
    reference = _internal.get()
    return (
        Origin(kind="plugin", plugin=plugin.module_name, ref=reference)
        if plugin
        else Origin(kind="system", ref=reference)
        if reference
        else Origin()
    )


def is_internal_input() -> bool:
    """Identify program-generated dispatch without interpreting native event fields."""
    return _internal.get() is not None


@contextmanager
def internal_input(reference: str) -> Generator[None]:
    """Mark generated native input and correlate implicit plugin output.

    Generated input is not a human Messaging fact and cannot reuse a committed
    event's message reference. Native replies retain their actual plugin identity
    and receive this reference; explicit producer origins retain precedence.
    Child tasks inherit the association. Exiting restores the previous scope.
    """
    if not reference or len(reference) > 512:  # noqa: PLR2004 - Origin.ref boundary.
        reason = "内部输入需要不超过 512 字符的关联标识"
        raise ValueError(reason)
    token = _internal.set(reference)
    try:
        yield
    finally:
        _internal.reset(token)


@contextmanager
def origin(value: Origin) -> Generator[None]:
    """Scope content provenance across awaited sends and restore the caller context."""
    token = _current.set(value)
    try:
        yield
    finally:
        _current.reset(token)
