"""Provide shared Runner scenarios and fixtures for Harness tests."""

import json
from collections import deque
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest
from pydantic import BaseModel

from apeiria.db import Database, initialize
from apeiria.harness import Run, RunContext
from apeiria.harness.execution.runner import (
    Delivery,
    Runner,
)
from apeiria.harness.facts.runs import Runs
from apeiria.harness.tools import (
    Tools,
)
from apeiria.messaging import ChannelKey, NewMessage
from apeiria.messaging.messages import Messages
from apeiria.models import (
    AssistantMessage,
    CacheRetention,
    GenerationConfig,
    GenerationRequest,
    GenerationResult,
    ModelCapabilities,
    ModelRef,
    ReasoningLevel,
    ToolCall,
    Usage,
    WireCompat,
)
from apeiria.models.generation.transcript import default_compat
from tests.support.builtin_tools import register
from tests.support.facts import facts as build_facts

MODEL = ModelRef(supplier="fixture", model="fixture")


class EmptyFields(BaseModel):
    """Declare a privileged test action without model-controlled arguments."""


class LookupFields(BaseModel):
    """Carry a fixture query that differentiates valid reads."""

    query: str


@dataclass
class Script:
    """Provide deterministic model responses while capturing real consumer requests."""

    replies: deque = field(default_factory=deque)
    requests: list[GenerationRequest] = field(default_factory=list)
    context_window: int | None = None
    reasoning_level: ReasoningLevel | None = None
    cache_retention: CacheRetention = "none"

    def capabilities(self, _reference: ModelRef) -> ModelCapabilities:
        """Expose only explicitly configured context-window facts to Runner."""
        return ModelCapabilities(
            context_window=self.context_window,
            max_output_tokens=1024 if self.context_window is not None else None,
        )

    def compat(self, _reference: ModelRef) -> WireCompat:
        """Return the protocol defaults used by this Chat-compatible fake."""
        return default_compat("chat_completions")

    def generation_config(self, _reference: ModelRef) -> GenerationConfig:
        """Expose fixed Chat-compatible defaults for request construction."""
        return GenerationConfig(
            protocol="chat_completions",
            model_id="fixture",
            reasoning_level=self.reasoning_level,
            cache_retention=self.cache_retention,
            identity="c" * 64,
        )

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        """Await optional barriers to test events arriving during actual generation."""
        self.requests.append(request)
        value = self.replies.popleft()
        if callable(value):
            value = await value(request)
        if isinstance(value, Exception):
            raise value
        return value


def calls(*values: tuple[str, str, dict], finish="complete") -> GenerationResult:
    """Keep provider call IDs, names and raw arguments in their neutral form."""
    return GenerationResult(
        call_id="generation",
        finish=finish,
        usage=Usage(),
        message=AssistantMessage(
            content=tuple(
                ToolCall(id=identity, name=name, arguments=json.dumps(arguments))
                for identity, name, arguments in values
            ),
        ),
    )


@asynccontextmanager
async def _runtime(tmp_path, *, watchdog: bool = False) -> AsyncGenerator:
    """Own a temporary message store and loop with an explicit platform boundary."""
    path = tmp_path / "runner.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    runs = Runs(database.gate, messages)
    records = build_facts(database.gate)
    tools = Tools()
    register(tools)
    script = Script()
    sent = []
    receipts = deque()

    async def send(channel, text, origin, _source) -> Delivery:
        """Record the same AI source a native adapter would persist after acceptance."""
        sent.append((channel, text, origin))
        if receipts:
            return receipts.popleft()
        saved = await messages.record(
            NewMessage(
                channel=ChannelKey.model_validate(
                    channel.model_dump(exclude={"id", "last_seq"})
                ),
                direction="out",
                sender="bot",
                sender_kind="bot",
                text=text,
                origin=origin,
            )
        )
        return Delivery(status="sent", messages=(saved.message.ref,))

    async def allow(_invocation, _context) -> str:
        """Grant only this controlled fixture's current-conversation operations."""
        return "allow"

    runner = Runner(
        runs,
        steps=records.steps,
        tasks=records.tasks,
        actions=records.actions,
        content=records.content,
        messages=messages,
        models=script,
        tools=tools,
        sender=send,
        policy=allow,
        watchdog_model=MODEL if watchdog else None,
        watchdog_interval_steps=2,
    )
    try:
        yield runner, runs, records, messages, script, sent, receipts
    finally:
        await runner.background_tasks.close()
        await database.close()


@pytest.fixture
async def runtime(tmp_path) -> AsyncGenerator:
    """Own a temporary message store and loop with an explicit platform boundary."""
    async with _runtime(tmp_path) as value:
        yield value


@pytest.fixture
async def watchdog_runtime(tmp_path) -> AsyncGenerator:
    """Provide the same Runner with a bounded watchdog model."""
    async with _runtime(tmp_path, watchdog=True) as value:
        yield value


async def admit(runs, messages) -> Run:
    """Create source authority exclusively through committed Messaging input."""
    saved = (
        await messages.record(
            NewMessage(
                channel=ChannelKey(
                    platform="fixture", bot="bot", kind="group", target="room"
                ),
                direction="in",
                sender="alice",
                sender_name="Alice",
                sender_kind="user",
                text="hello",
                external_id="input",
            )
        )
    ).message
    await runs.admit(saved.ref)
    return await runs.claim(saved.channel_id, RunContext())


async def complete_context_turn(
    runner,
    runs,
    messages,
    contexts,
    script,
    text: str,
    *,
    enqueue_reply: bool = True,
    external_id: str | None = None,
) -> Run:
    """Persist one ordinary turn so a later Run can compact closed history."""
    saved = (
        await messages.record(
            NewMessage(
                channel=ChannelKey(
                    platform="fixture", bot="bot", kind="group", target="room"
                ),
                direction="in",
                sender="alice",
                sender_kind="user",
                text=text,
                external_id=external_id,
            )
        )
    ).message
    await runs.admit(saved.ref)
    snapshot = await contexts.get(saved.channel_id)
    run = await runs.claim(
        saved.channel_id,
        RunContext(
            mode=snapshot.mode,
            generation=snapshot.generation,
            context_revision=snapshot.revision,
            context_turn_count=len(snapshot.turns),
            cursor_id=snapshot.cursor_id,
            cursor_seq=snapshot.cursor_seq,
        ),
    )
    prepared = await contexts.prepare(snapshot, run.inputs)
    if enqueue_reply:
        script.replies.append(calls((f"end-{text[:4]}", "end_turn", {})))
    return await runner.execute(run, MODEL, owners=owners, context=prepared)


def owners() -> tuple[str, ...]:
    """Read current native owners anew before every model step."""
    return ("apeiria",)
