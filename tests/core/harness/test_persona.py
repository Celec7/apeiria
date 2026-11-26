"""Verify Harness context, review, persona and retention boundaries."""

import asyncio
from unittest.mock import AsyncMock

from apeiria.db import Database, initialize
from apeiria.harness import Settings
from apeiria.harness.context.contexts import Contexts
from apeiria.harness.facts.materials import Materials
from apeiria.harness.facts.runs import Runs
from apeiria.harness.personas.service import Personas
from apeiria.harness.runtime.owners import Runtime
from apeiria.harness.runtime.service import Harness
from apeiria.harness.types import PersonaDraft
from apeiria.messaging import (
    ChannelKey,
    NewMessage,
)
from apeiria.messaging.messages import Messages
from apeiria.models import (
    ModelRef,
)


async def test_persona_switch_cancels_active_run_and_keeps_pending(tmp_path) -> None:
    """Cancel claimed work and run only pending input under the new persona."""
    path = tmp_path / "switch.sqlite"
    initialize(path)
    database = Database(path)
    messages = Messages(database.gate)
    runs = Runs(database.gate, messages)
    personas = Personas(database.gate)
    contexts = Contexts(messages, Materials(database.gate), runs=runs)
    entered = asyncio.Queue()
    finished = asyncio.Event()

    class Probe:
        calls = 0

        async def execute(self, run, _model, **options: object):
            self.calls += 1
            await entered.put((run, options))
            if self.calls == 1:
                await asyncio.Future()
            result = await runs.finish(run.id, "silent")
            finished.set()
            return result

    from types import SimpleNamespace

    harness = Harness(
        Runtime(
            Settings(enabled=True, model=ModelRef(supplier="local", model="model")),
            runs,
            SimpleNamespace(
                execute=Probe().execute,
                background_tasks=SimpleNamespace(
                    recover=AsyncMock(),
                    cancel_run=AsyncMock(),
                    cancel_channel=AsyncMock(),
                    close=AsyncMock(),
                ),
            ),
            owners=lambda: (),
            personas=personas,
            contexts=contexts,
        )
    )

    async def save(text: str, external_id: str):
        return (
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

    try:
        first = await save("claimed", "first")
        await harness.submit(first.ref)
        old_run, options = await asyncio.wait_for(entered.get(), 5)
        assert options["persona"] == "你是一个友善的网友。"
        pending = await save("not yet claimed", "pending")
        await harness.submit(pending.ref)
        command = await save("/persona Quiet", "control")
        persona = await personas.create(
            PersonaDraft(title="Quiet", body="Listen before speaking.")
        )
        assert await harness.choose_persona(command.ref, persona.id)
        new_run, new_options = await asyncio.wait_for(entered.get(), 5)
        await asyncio.wait_for(finished.wait(), 5)
        assert (await runs.get(old_run.id)).status == "cancelled"
        assert new_run.inputs == (pending.ref,)
        assert new_run.context.persona == persona.id
        assert new_options["persona"] == "Listen before speaking."
        assert (await contexts.get(first.channel_id)).persona_id == persona.id
    finally:
        await harness.close()
        await database.close()
