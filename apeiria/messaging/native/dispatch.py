"""Isolate native command waits through NoneBot's MatcherProvider extension."""

import asyncio
from collections import defaultdict
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field

from nonebot.adapters import Bot, Event
from nonebot.exception import IgnoredException
from nonebot.log import logger
from nonebot.matcher import (
    DEFAULT_PROVIDER_CLASS,
    Matcher,
    MatcherProvider,
    matchers,
)
from nonebot.message import (
    event_preprocessor,
    handle_event,
    run_postprocessor,
    run_preprocessor,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator

from apeiria.messaging.origin import internal_input
from apeiria.messaging.types import MessageError

MAX_RESPONDERS = 32
CANCELLATION_GRACE = 1.0


class DispatchObservation(BaseModel):
    """Retain native observations without asserting plugin business success."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidates: int = Field(ge=0)
    completed: int = Field(ge=0)
    failed: bool
    limited: bool
    waiting: int = Field(ge=0)
    registrations: int = Field(ge=0)
    background: int = Field(ge=0)
    plugins: tuple[str, ...]

    @model_validator(mode="after")
    def consistent_counts(self) -> DispatchObservation:
        """Keep observed execution and waiting counts within their parent sets."""
        if self.completed > self.candidates or self.waiting > self.registrations:
            reason = "原生分发观察数量不一致"
            raise ValueError(reason)
        return self


@dataclass
class _Scope:
    """Own a disposable native matcher view inherited only by dispatch child tasks."""

    values: defaultdict[int, list[type[Matcher]]]
    initial: frozenset[type[Matcher]]
    event: Event
    closed: bool = False
    entered: bool = False
    candidates: int = 0
    completed: int = 0
    failed: bool = False
    limited: bool = False
    plugins: set[str] = field(default_factory=set)

    def result(self) -> DispatchObservation:
        """Count discarded registrations separately from observed handler completion."""
        created = {
            matcher
            for group in self.values.values()
            for matcher in group
            if matcher not in self.initial
        }
        return DispatchObservation(
            candidates=self.candidates,
            completed=self.completed,
            failed=self.failed,
            limited=self.limited,
            waiting=sum(matcher.temp for matcher in created),
            registrations=len(created),
            background=len(_owned_tasks(self)),
            plugins=tuple(sorted(self.plugins)),
        )


_active: ContextVar[_Scope | None] = ContextVar(
    "apeiria_command_dispatch", default=None
)


class _Provider(MatcherProvider):
    """Preserve native storage outside a dispatch and use its finite view inside."""

    def __init__(self, existing: Mapping[int, list[type[Matcher]]]) -> None:
        """Adopt native matcher lists without changing their implementations."""
        self._base = defaultdict(list, existing)

    def _storage(self) -> defaultdict[int, list[type[Matcher]]]:
        """Prevent inherited background tasks from escaping a closed dispatch view."""
        scope = _active.get()
        if scope is None:
            return self._base
        if scope.closed:
            reason = "内部命令分发已结束，不能再访问其 Matcher 视图"
            raise MessageError(reason)
        return scope.values

    def __getitem__(self, key: int) -> list[type[Matcher]]:
        """Return the list used directly by native Matcher creation and dispatch."""
        return self._storage()[key]

    def __setitem__(self, key: int, value: list[type[Matcher]]) -> None:
        """Keep native list replacement confined to the current dispatch view."""
        self._storage()[key] = value

    def __delitem__(self, key: int) -> None:
        """Keep native priority removal confined to the current dispatch view."""
        del self._storage()[key]

    def __iter__(self) -> Iterator[int]:
        """Preserve native priority enumeration for the current dispatch view."""
        return iter(self._storage())

    def __len__(self) -> int:
        """Expose the current view's number of priority groups."""
        return len(self._storage())


def install() -> None:
    """Install native storage isolation once, refusing unrelated custom providers."""
    if isinstance(matchers.provider, _Provider):
        return
    if type(matchers.provider) is not DEFAULT_PROVIDER_CLASS:
        reason = "当前自定义 MatcherProvider 无法保证内部命令隔离"
        raise MessageError(reason)
    matchers.set_provider(_Provider)

    event_preprocessor(_generated)
    run_preprocessor(_candidate)
    run_postprocessor(_completed)


async def _generated(event: Event) -> None:
    """Prevent native event recursion before rules or temporary matcher removal."""
    scope = _active.get()
    if scope is None:
        return
    if scope.closed or scope.entered or event is not scope.event:
        reason = "内部命令不允许嵌套或迟到的原生分发"
        raise IgnoredException(reason)
    scope.entered = True


async def _candidate(event: Event) -> None:
    """Bound native responders without bypassing rules or native permissions."""
    scope = _active.get()
    if scope is None:
        return
    if scope.closed or event is not scope.event:
        reason = "内部命令不允许嵌套或迟到的原生分发"
        raise IgnoredException(reason)
    scope.candidates += 1
    if scope.candidates > MAX_RESPONDERS:
        scope.limited = True
        reason = "内部命令已达到原生响应器数量限制"
        raise IgnoredException(reason)


async def _completed(
    matcher: Matcher, event: Event, exception: Exception | None
) -> None:
    """Capture native completion and failure independently from plugin replies."""
    scope = _active.get()
    if scope is None or event is not scope.event:
        return
    scope.completed += 1
    scope.failed |= exception is not None
    if matcher.plugin is not None:
        scope.plugins.add(matcher.plugin.module_name)


def available() -> bool:
    """Reject provider replacement and nested dispatch before any platform effect."""
    return isinstance(matchers.provider, _Provider) and _active.get() is None


def _owned_tasks(scope: _Scope) -> tuple[asyncio.Task[object], ...]:
    """Identify native child tasks by exact inherited context, never timing."""
    current = asyncio.current_task()
    return tuple(
        task
        for task in asyncio.all_tasks()
        if task is not current and task.get_context().get(_active) is scope
    )


async def _cancel(scope: _Scope) -> None:
    """Cancel shielded native tasks and bound the wait for cooperative cleanup."""
    tasks = _owned_tasks(scope)
    for task in tasks:
        task.cancel()
    if tasks:
        done, pending = await asyncio.wait(tasks, timeout=CANCELLATION_GRACE)
        await asyncio.gather(*done, return_exceptions=True)
        if pending:
            logger.warning(
                "{} native dispatch tasks remained after cancellation; "
                "effects may be unknown",
                len(pending),
            )


async def dispatch(bot: Bot, event: Event, reference: str) -> DispatchObservation:
    """Use the native dispatcher once with isolated waits and generated provenance.

    Existing temporary matchers are absent from this dispatch's native view.
    Registrations created by the command never enter the global view, even when
    created by a background task after dispatch. Cancellation still propagates;
    it does not undo plugin effects or guarantee background business work stopped.
    """
    if not available():
        reason = "内部命令分发未就绪、被替换或正在嵌套执行"
        raise MessageError(reason)
    values = defaultdict(
        list,
        {
            priority: [matcher for matcher in group if not matcher.temp]
            for priority, group in matchers.items()
        },
    )
    scope = _Scope(
        values=values,
        initial=frozenset(matcher for group in values.values() for matcher in group),
        event=event,
    )
    token = _active.set(scope)
    native: asyncio.Task[None] | None = None
    try:
        with internal_input(reference):
            native = asyncio.create_task(handle_event(bot, event))
            await asyncio.shield(native)
        return scope.result()
    finally:
        scope.closed = True
        try:
            if native is not None and not native.done():
                await _cancel(scope)
        finally:
            scope.values.clear()
            _active.reset(token)
