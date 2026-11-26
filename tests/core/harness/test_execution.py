"""Verify Harness admission, execution, runtime, attention and retention."""

import json

import pytest

from apeiria.harness import (
    HarnessError,
    RunEnded,
    RunStarted,
    StepStarted,
)
from apeiria.harness.execution.runner import Delivery
from apeiria.harness.types import (
    DeliveryObserved,
    ToolFinished,
)
from apeiria.messaging import (
    ChannelKey,
    NewMessage,
    Origin,
)
from tests.support.harness import incoming
from tests.support.harness import owners as owners
from tests.support.harness_attention import clock as clock
from tests.support.harness_runner import (
    MODEL,
    admit,
    calls,
)
from tests.support.harness_runner import owners as runner_owners
from tests.support.harness_runner import runtime as runtime
from tests.support.harness_runner import watchdog_runtime as watchdog_runtime

GROUP = ChannelKey(platform="onebot", bot="bot", kind="group", target="room")


async def test_admission_persisted_user_only(owners) -> None:
    """Accept one persisted human or unknown input and reject Bot/plugin origins."""
    runs, messages, _ = owners
    user = await incoming(messages, "hello")
    accepted = await runs.admit(user.ref)
    assert accepted.reference == user.ref
    assert await runs.admit(user.ref) == accepted

    bot = (
        await messages.record(
            NewMessage(
                channel=user.channel,
                direction="out",
                sender="bot",
                sender_kind="bot",
                text="reply",
            )
        )
    ).message
    with pytest.raises(HarnessError):
        await runs.admit(bot.ref)
    plugin = await incoming(
        messages, "plugin", origin=Origin(kind="plugin", plugin="example")
    )
    with pytest.raises(HarnessError):
        await runs.admit(plugin.ref)


async def test_run_fact_order_and_terminal_status(runtime) -> None:
    """Persist input, step, tool, delivery and terminal facts in executable order."""
    runner, runs, records, messages, script, sent, _ = runtime
    run = await admit(runs, messages)
    script.replies.append(
        calls(
            ("send", "send_message", {"text": "hello"}),
            ("end", "end_turn", {}),
        )
    )
    result = await runner.execute(run, MODEL, owners=runner_owners)
    assert result.status == "finished"
    assert [item[1] for item in sent] == ["hello"]
    facts = [event.fact for event in await records.events.for_run(run.id)]
    kinds = [type(fact) for fact in facts]
    assert kinds[0] is RunStarted
    assert kinds.index(RunStarted) < kinds.index(StepStarted)
    assert kinds.index(StepStarted) < kinds.index(ToolFinished)
    assert kinds.index(ToolFinished) < kinds.index(RunEnded)
    assert isinstance(facts[-1], RunEnded)
    assert (await runs.get(run.id)).status == "finished"


@pytest.mark.parametrize(
    ("status", "outcome"), [("failed", "silent"), ("unknown", "failed")]
)
async def test_delivery_failed_unknown_and_stop_batch(runtime, status, outcome) -> None:
    """Stop remaining bubbles after a failed or unknown external effect."""
    runner, runs, records, messages, script, sent, receipts = runtime
    run = await admit(runs, messages)
    receipts.append(Delivery(status=status))
    script.replies.extend(
        [
            calls(
                ("first", "send_message", {"text": "one"}),
                ("second", "send_message", {"text": "two"}),
                ("end", "end_turn", {}),
            ),
            calls(("end", "end_turn", {})),
        ]
    )
    assert (await runner.execute(run, MODEL, owners=runner_owners)).status == outcome
    assert len(sent) == 1
    outcomes = [
        event.fact
        for event in await records.events.for_run(run.id)
        if isinstance(event.fact, ToolFinished)
    ]
    assert [item.status for item in outcomes] == [
        status,
        "not_executed",
        "not_executed",
        "success",
    ]


async def test_known_failed_delivery_can_be_recovered(runtime) -> None:
    """Allow a later confirmed send to finish a Run after a rejected attempt."""
    runner, runs, records, messages, script, sent, receipts = runtime
    run = await admit(runs, messages)
    receipts.append(Delivery(status="failed"))
    script.replies.extend(
        [
            calls(("first", "send_message", {"text": "rejected"})),
            calls(
                ("second", "send_message", {"text": "corrected"}),
                ("end", "end_turn", {}),
            ),
        ]
    )
    result = await runner.execute(run, MODEL, owners=runner_owners)
    assert result.status == "finished"
    assert [item[1] for item in sent] == ["rejected", "corrected"]
    facts = [event.fact for event in await records.events.for_run(run.id)]
    assert [item.status for item in facts if isinstance(item, DeliveryObserved)] == [
        "failed",
        "sent",
    ]


async def test_invalid_tool_batch_executes_nothing(runtime) -> None:
    """Validate every call in a batch before executing its first side effect."""
    runner, runs, records, messages, script, sent, _ = runtime
    run = await admit(runs, messages)
    script.replies.extend(
        [
            calls(
                ("first", "send_message", {"text": "must not send"}),
                ("bad", "end_turn", {"unknown": True}),
            ),
            calls(("first", "end_turn", {})),
        ]
    )
    result = await runner.execute(run, MODEL, owners=runner_owners)
    assert result.status == "silent"
    assert sent == []
    responses = script.requests[1].messages[-2:]
    assert [json.loads(item.content[0].text)["status"] for item in responses] == [
        "not_executed",
        "not_executed",
    ]
    assert (await records.events.replay(run.channel_id)).runs[0].status == "silent"
