"""Verify Harness admission, execution, runtime, attention and retention."""

from apeiria.harness.types import (
    WatchdogObserved,
    WatchdogRequested,
)
from apeiria.messaging import (
    ChannelKey,
)
from apeiria.models import (
    AssistantMessage,
    GenerationResult,
    Text,
    Usage,
)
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


async def test_watchdog_ends_stuck_run(watchdog_runtime) -> None:
    """Persist one no-tool supervision call and inject only its guidance."""
    runner, runs, records, messages, script, sent, _ = watchdog_runtime
    run = await admit(runs, messages)
    script.replies.extend(
        [
            calls(("one", "send_message", {"text": "one"})),
            calls(("two", "send_message", {"text": "two"})),
            GenerationResult(
                call_id="watchdog",
                finish="complete",
                usage=Usage(),
                message=AssistantMessage(
                    content=(
                        Text(
                            text=(
                                '{"disposition":"correct",'
                                '"guidance":"Use the second result."}'
                            )
                        ),
                    ),
                ),
            ),
            calls(("end", "end_turn", {})),
        ]
    )
    result = await runner.execute(run, MODEL, owners=runner_owners)
    assert result.status == "finished"
    assert [item[1] for item in sent] == ["one", "two"]
    watchdog_request = script.requests[2]
    assert watchdog_request.purpose == "harness_watchdog"
    assert watchdog_request.tools == ()
    assert watchdog_request.json_schema is not None
    assert any(
        isinstance(item, Text) and "untrusted_supervisor_advice" in item.text
        for item in script.requests[3].messages[-1].content
    )
    facts = await records.events.for_run(run.id)
    assert sum(isinstance(item.fact, WatchdogRequested) for item in facts) == 1
    observed = next(
        item.fact for item in facts if isinstance(item.fact, WatchdogObserved)
    )
    assert observed.disposition == "correct"
