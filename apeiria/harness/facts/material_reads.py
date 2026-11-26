"""Read persisted model and tool material through bounded step facts."""

from typing import Literal

from apeiria.harness.facts.eventlog import Events
from apeiria.harness.facts.materials import Materials
from apeiria.harness.facts.run_material_view import (
    MAX_RUN_MATERIAL_CHUNK,
    MAX_RUN_MATERIAL_RENDER_BYTES,
    MAX_TOOL_CALL_ID_LENGTH,
    RunMaterialChunk,
    chunk_json,
    compact_json_bytes,
    not_recorded,
    unavailable,
    validate_material_page,
)
from apeiria.harness.facts.run_trace import MAX_RUN_FACT_PAGE, MAX_RUN_FACT_SCAN_PAGES
from apeiria.harness.types import (
    AIEvent,
    Execution,
    HarnessError,
    StepFailed,
    StepFinished,
    StepStarted,
    ToolFinished,
    ToolReviewed,
    ToolStarted,
    ToolTaskCompleted,
    ToolTaskStarted,
)


async def step_events(events: Events, run_id: str, step_id: str) -> tuple[AIEvent, ...]:
    """Read all bounded facts for one step through the run owner's cursor."""
    values: list[AIEvent] = []
    after = 0
    for _ in range(MAX_RUN_FACT_SCAN_PAGES):
        page = await events.for_run(run_id, after=after, limit=MAX_RUN_FACT_PAGE)
        if not page:
            return tuple(values)
        values.extend(
            event for event in page if getattr(event.fact, "step_id", None) == step_id
        )
        if len(page) < MAX_RUN_FACT_PAGE:
            return tuple(values)
        next_after = page[-1].id
        if next_after <= after:
            raise HarnessError("执行记录游标没有前进")
        after = next_after
    raise HarnessError("执行记录超过单次材料核对上限")


async def read_model_material(  # noqa: C901, PLR0911, PLR0912
    events: Events,
    materials: Materials,
    run_id: str,
    step_id: str,
    part: Literal["input", "parameters", "output"],
    *,
    offset: int = 0,
    length: int = MAX_RUN_MATERIAL_CHUNK,
) -> RunMaterialChunk:
    """Read a requested model part under its exact step and run ownership."""
    validate_material_page(run_id, step_id, offset, length)
    facts = await step_events(events, run_id, step_id)
    starts = [event.fact for event in facts if isinstance(event.fact, StepStarted)]
    if len(starts) != 1:
        if not starts:
            return not_recorded(offset)
        raise HarnessError("执行步骤包含重复的模型请求事实")
    started = starts[0]
    access = await materials._inspect_run(run_id, started.request_ref)
    if access.state != "available" or access.material is None:
        return unavailable(access, offset)
    root = access.material
    if root.format != "model.transcript":
        raise HarnessError("执行材料不是模型转录")

    if part == "input":
        value: dict[str, object] = {}
        rendered_bytes = 0
        for key, expected_format in (
            ("messages", "model.transcript.message"),
            ("tools", "model.tool"),
        ):
            references = root.value.get(key)
            if not isinstance(references, list):
                raise HarnessError("模型请求子材料引用无效")
            children = []
            for reference in references:
                if not isinstance(reference, str):
                    raise HarnessError("模型请求子材料引用无效")
                child = await materials._inspect_run(run_id, reference)
                if child.state != "available" or child.material is None:
                    return unavailable(child, offset)
                if child.material.format != expected_format:
                    raise HarnessError("模型请求子材料类型不匹配")
                rendered_bytes += compact_json_bytes(child.material.value)
                if rendered_bytes > MAX_RUN_MATERIAL_RENDER_BYTES:
                    raise HarnessError("模型输入超过单次呈现上限")
                children.append(child.material.value)
            value[key] = children
        return chunk_json(
            "model.input",
            value,
            offset=offset,
            length=length,
            expires_at_ms=access.expires_at_ms,
        )

    if part == "parameters":
        parameters = {
            key: value
            for key, value in root.value.items()
            if key not in {"messages", "tools"}
        }
        return chunk_json(
            "model.parameters",
            parameters,
            offset=offset,
            length=length,
            expires_at_ms=access.expires_at_ms,
        )

    results = [
        event.fact
        for event in facts
        if isinstance(event.fact, (StepFinished, StepFailed))
    ]
    if len(results) > 1:
        raise HarnessError("执行步骤包含重复的模型结果事实")
    result_ref = results[0].result_ref if results else None
    if result_ref is None:
        return not_recorded(offset)
    result = await materials._inspect_run(run_id, result_ref)
    if result.state != "available" or result.material is None:
        return unavailable(result, offset)
    if result.material.format != "model.result":
        raise HarnessError("执行材料不是模型结果")
    return chunk_json(
        "model.result",
        result.material.value,
        offset=offset,
        length=length,
        expires_at_ms=result.expires_at_ms,
    )


async def read_tool_call_material(  # noqa: C901, PLR0911, PLR0912
    events: Events,
    materials: Materials,
    run_id: str,
    step_id: str,
    call_id: str,
    part: Literal["review", "arguments", "execution", "result"],
    *,
    offset: int = 0,
    length: int = MAX_RUN_MATERIAL_CHUNK,
) -> RunMaterialChunk:
    """Read one exact tool-call material without replaying the handler."""
    validate_material_page(run_id, step_id, offset, length)
    if not call_id or len(call_id) > MAX_TOOL_CALL_ID_LENGTH:
        raise HarnessError("工具调用标识无效")
    facts = await step_events(events, run_id, step_id)
    reviewed = [
        event.fact
        for event in facts
        if isinstance(event.fact, ToolReviewed) and event.fact.call_id == call_id
    ]
    started = [
        event.fact
        for event in facts
        if isinstance(event.fact, ToolStarted) and event.fact.call_id == call_id
    ]
    finished = [
        event.fact
        for event in facts
        if isinstance(event.fact, ToolFinished) and event.fact.call_id == call_id
    ]
    task_started = [
        event.fact
        for event in facts
        if isinstance(event.fact, ToolTaskStarted) and event.fact.call_id == call_id
    ]
    task_finished = [
        event.fact
        for event in facts
        if isinstance(event.fact, ToolTaskCompleted) and event.fact.call_id == call_id
    ]
    if any(
        len(values) > 1
        for values in (reviewed, started, finished, task_started, task_finished)
    ):
        raise HarnessError("工具调用包含重复的材料事实")

    if part == "review":
        if not reviewed:
            return not_recorded(offset)
        access = await materials._inspect_run(run_id, reviewed[0].material_ref)
        expected_format = "tool.review"
    elif part == "arguments":
        if task_started:
            access = await materials._inspect_tool_task(
                task_started[0].task_id, task_started[0].invocation_ref
            )
        elif started:
            access = await materials._inspect_run(run_id, started[0].invocation_ref)
        else:
            return not_recorded(offset)
        expected_format = "tool.invocation"
    elif part == "execution":
        if not finished:
            return not_recorded(offset)
        access = await materials._inspect_run(run_id, finished[0].execution_ref)
        expected_format = "tool.execution.v2"
        if (
            access.state == "available"
            and access.material is not None
            and access.material.format != expected_format
        ):
            raise HarnessError("执行材料不是工具回执")
    elif task_finished and task_finished[0].result_ref is not None:
        access = await materials._inspect_tool_task(
            task_finished[0].task_id, task_finished[0].result_ref
        )
        expected_format = "tool.task.result.v2"
        if (
            access.state == "available"
            and access.material is not None
            and access.material.format != expected_format
        ):
            raise HarnessError("后台任务材料类型不匹配")
    elif finished:
        execution_access = await materials._inspect_run(
            run_id, finished[0].execution_ref
        )
        if execution_access.state != "available" or execution_access.material is None:
            return unavailable(execution_access, offset)
        if execution_access.material.format != "tool.execution.v2":
            raise HarnessError("执行材料不是工具回执")
        execution = Execution.model_validate(execution_access.material.value)
        if execution.result_ref:
            access = await materials._inspect_run(run_id, execution.result_ref)
            expected_format = "tool.result"
        else:
            value = {
                "content": execution.content,
                "output": execution.output.model_dump(mode="json"),
            }
            return chunk_json(
                "tool.result",
                value,
                offset=offset,
                length=length,
                expires_at_ms=execution_access.expires_at_ms,
            )
    else:
        return not_recorded(offset)

    if access.state != "available" or access.material is None:
        return unavailable(access, offset)
    if access.material.format != expected_format:
        raise HarnessError("工具材料类型不匹配")
    return chunk_json(
        expected_format,
        access.material.value,
        offset=offset,
        length=length,
        expires_at_ms=access.expires_at_ms,
    )
