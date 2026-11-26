"""Execute only fully validated tool batches with fresh checks and durable hooks."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Literal, Protocol

from nonebot.log import logger

from apeiria.harness.types import (
    BatchResult,
    Err,
    Execution,
    HarnessError,
    Invocation,
    ReviewError,
    ReviewObservation,
    ReviewReport,
    ToolError,
    ToolOutput,
    ToolRecordError,
)
from apeiria.models import RecordError, Tool

from .authoring import ConfirmedNotice, Notice, ToolContext
from .capabilities import ObservationSink
from .context import (
    CallScope,
    ContextFactory,
    ToolCallContext,
    close_context,
    pending_notice,
)
from .definitions import Batch, Tools, _Prepared
from .ports import TaskPort

Policy = Callable[
    [Invocation, ToolContext], Awaitable[Literal["allow", "deny", "review"]]
]
Reviewer = Callable[[Invocation, Tool, ToolContext], Awaitable[ReviewReport]]


class Recorder(Protocol):
    """Require persistence before business work and after its observed outcome."""

    async def reviewed(self, invocation: Invocation, report: ReviewReport) -> str:
        """Persist the review material and outcome before execution can proceed."""
        ...

    async def started(self, invocation: Invocation) -> None:
        """Persist an intent before allowing the business handler to start."""
        ...

    async def finished(self, execution: Execution) -> Execution | None:
        """Persist the result and optionally return its bounded model presentation."""
        ...


def _rejected(code: str, message: str) -> ToolOutput:
    """Describe a known unexecuted action without inventing a business failure."""
    return ToolOutput(phase="not_started", error=ToolError(code=code, message=message))


def _render(output: ToolOutput, prepared: _Prepared) -> tuple[str, bool]:
    """Protect control facts from custom rendering and retain a generic fallback."""
    dump = output.model_dump(mode="json", exclude_defaults=True, exclude_none=True)
    for key in ("business", "phase", "unknown", "task_id", "status"):
        dump.pop(key, None)
    content = {
        "status": output.status,
        **dump,
        "source": {
            "kind": "tool_result",
            "owner": prepared.invocation.owner,
            "name": prepared.invocation.name,
            "content_trust": "untrusted_reference",
        },
    }
    failed = False
    if prepared.definition.render is not None and output.status == "success":
        body: object = None
        try:
            body = prepared.definition.render(output.model_copy(deep=True))
        except Exception:  # noqa: BLE001 - retain the known business result.
            failed = True
        if isinstance(body, str):
            content.pop("data", None)
            content["content"] = body
        else:
            logger.error(
                "Tool {} presentation failed; retaining its business outcome",
                prepared.invocation.wire_name,
            )
            failed = True
    return json.dumps(content, ensure_ascii=False, allow_nan=False), failed


def _execution(
    prepared: _Prepared,
    output: ToolOutput,
    *,
    started: bool,
    elapsed_ms: int,
    review: ReviewObservation | None = None,
    observations: ObservationSink | None = None,
) -> Execution:
    """Freeze actual outcome before any observer or renderer can mutate input data."""
    if observations is not None:
        output = observations.merge(output)
    value = output.model_copy(deep=True)
    content, failed = _render(value, prepared)
    return Execution(
        invocation=prepared.invocation,
        output=value,
        content=content,
        review=review,
        started=started,
        elapsed_ms=elapsed_ms,
        presentation_failed=failed,
    )


class Executor:
    """Own sequencing and checks without owning plugins, policies or lifecycle."""

    def __init__(
        self,
        tools: Tools,
        recorder: Recorder,
        policy: Policy,
        contexts: ContextFactory,
        background: TaskPort,
        *,
        reviewer: Reviewer | None = None,
    ) -> None:
        """Bind explicit owners; review absence never becomes automatic approval."""
        self._tools = tools
        self._recorder = recorder
        self._policy = policy
        self._contexts = contexts
        self._background = background
        self._reviewer = reviewer

    async def execute(
        self,
        batch: Batch,
        scope: CallScope,
        deadline: float,
    ) -> BatchResult:
        """Run serially, preserving completed effects and skipping a failed tail."""
        results: list[Execution] = []
        ended = False
        for index, prepared in enumerate(batch._calls):
            try:
                value = await self._invoke(prepared, scope, deadline)
            except asyncio.CancelledError:
                await self._skip(batch._calls[index + 1 :], results, "cancelled")
                raise
            results.append(value)
            if value.output.status != "success":
                await self._skip(
                    batch._calls[index + 1 :], results, "previous_not_successful"
                )
                break
            ended = prepared.definition.control == "finish"
        return BatchResult(executions=tuple(results), ended=ended)

    async def _skip(
        self, calls: tuple[_Prepared, ...], results: list[Execution], code: str
    ) -> None:
        """Record unexecuted calls explicitly instead of pretending they failed."""
        for prepared in calls:
            result = _execution(
                prepared, _rejected(code, "本次调用未执行"), started=False, elapsed_ms=0
            )
            retained = await self._recorder.finished(result)
            results.append(retained or result)

    async def _guard(  # noqa: C901, PLR0911 - fail-closed check stages.
        self, prepared: _Prepared, context: ToolContext
    ) -> tuple[ToolOutput | None, ReviewObservation | None]:
        """Recheck implementation and permission, binding review to exact arguments."""
        invocation = prepared.invocation
        if not self._tools.current(invocation):
            return _rejected("unavailable", "工具已经移除或由新注册替换"), None
        decision = await self._policy(invocation, context)
        if decision not in {"allow", "deny", "review"}:
            reason = "工具策略返回了未知决定"
            raise HarnessError(reason)
        if decision == "deny":
            return _rejected("access_denied", "当前作用域不允许此工具动作"), None
        rule = prepared.definition.review
        required = (
            rule(prepared.arguments.model_copy(deep=True)) if callable(rule) else rule
        )
        if not isinstance(required, bool):
            reason = "工具 Review 条件必须返回布尔值"
            raise HarnessError(reason)
        required = (
            required
            or pending_notice(context) is not None
            or (
                prepared.definition.background
                and prepared.definition.effects == "action"
            )
        )
        review = None
        if required or decision == "review":
            review = await self._review(prepared, context)
            if review.decision != "allow":
                code = (
                    "review_failed" if review.decision == "failed" else "review_denied"
                )
                message = review.reason or "本次工具调用未获自动审查通过"
                return _rejected(code, message), review
            decision = await self._policy(invocation, context)
            if decision not in {"allow", "deny", "review"}:
                reason = "工具策略返回了未知决定"
                raise HarnessError(reason)
            if decision == "deny":
                return _rejected("access_revoked", "审查期间权限已撤销"), review
            if decision == "review":
                return _rejected(
                    "review_required", "审查后仍需再次审查，未执行"
                ), review
        context.check()
        if not self._tools.current(invocation):
            return _rejected("unavailable", "工具注册已经变化，旧调用未执行"), review
        if not await self._tools.check_available(prepared.definition):
            return _rejected("unavailable", "工具当前前提不再满足"), review
        return None, review

    async def _review(
        self, prepared: _Prepared, context: ToolContext
    ) -> ReviewObservation:
        """Persist one review of the exact declaration before any tool effect."""
        report: ReviewReport
        if self._reviewer is None:
            report = ReviewReport(
                decision="failed",
                reason="本次工具调用需要自动审查，当前不可用",
                code="review_unavailable",
            )
        else:
            try:
                declaration = Tool.model_validate_json(prepared.definition.schema_json)
                report = await self._reviewer(prepared.invocation, declaration, context)
                if not isinstance(report, ReviewReport):
                    report = ReviewReport(
                        decision="failed",
                        reason="自动审查未返回有效记录，工具未执行",
                        code="invalid_result",
                    )
            except asyncio.CancelledError:
                raise
            except ReviewError as exc:
                report = ReviewReport(
                    decision="failed",
                    reason="本次自动审查未能完成，工具未执行",
                    call_id=exc.call_id,
                    code=exc.code,
                )
            except Exception:  # noqa: BLE001 - callback defects must fail closed.
                logger.exception("Automatic review callback failed")
                report = ReviewReport(
                    decision="failed",
                    reason="本次自动审查未能完成，工具未执行",
                    code="review_unavailable",
                )
        reference = await self._recorder.reviewed(prepared.invocation, report)
        return ReviewObservation(
            decision=report.decision,
            reason=report.reason,
            call_id=report.call_id,
            code=report.code,
            prompt_version=report.prompt_version,
            material_ref=reference,
        )

    @staticmethod
    async def _notice(
        prepared: _Prepared, context: ToolContext
    ) -> tuple[Notice | None, ToolOutput | None]:
        """Collect reviewed text without giving the callback a send capability."""
        callback = prepared.definition.notice
        if callback is None:
            return None, None
        try:
            notice = await callback(prepared.arguments.model_copy(deep=True), context)
            if notice is None or isinstance(notice, Notice):
                return notice, None
        except ReviewError as exc:
            return None, _rejected(exc.code, str(exc))
        except Exception:  # noqa: BLE001 - preparation cannot grant permission.
            logger.exception("Tool notice preparation failed")
        return None, _rejected("notice_unavailable", "无法准备执行告知")

    @staticmethod
    async def _confirm_notice(
        context: ToolCallContext, notice: Notice, review: ReviewObservation | None
    ) -> tuple[ToolCallContext, ToolOutput | None]:
        """Gate the handler on one confirmed pre-execution send."""
        if review is None:
            reason = "执行告知缺少审查记录"
            raise HarnessError(reason)
        delivery = await context.messages.send(notice.text)
        if isinstance(delivery, Err) or delivery.value.delivery != "sent":
            return context, _rejected("notice_unconfirmed", "执行告知未确认送达")
        return replace(
            context,
            confirmed_notice=ConfirmedNotice(
                notice, delivery.value, review.material_ref
            ),
        ), None

    async def _invoke(
        self, prepared: _Prepared, scope: CallScope, deadline: float
    ) -> Execution:
        """Persist intent, execute once and preserve known cancellation boundaries."""
        started = False
        began = time.monotonic()
        review = None
        observations = ObservationSink(prepared.invocation.owner)
        contexts = self._contexts
        context = contexts.for_call(
            scope,
            prepared.invocation,
            "read",
            deadline,
            observations=observations,
        )
        scoped = context
        try:
            async with asyncio.timeout_at(deadline):
                context.check()
                notice, output = await self._notice(prepared, context)
                if output is None:
                    if notice is not None:
                        context = replace(context, pending_notice=notice)
                    output, review = await self._guard(prepared, context)
                if output is None:
                    await self._recorder.started(prepared.invocation)
                    scoped = contexts.for_call(
                        scope,
                        prepared.invocation,
                        prepared.definition.effects,
                        deadline,
                        review=review,
                        observations=observations,
                    )
                    scoped.check()
                    started = True
                    if notice is not None:
                        scoped, output = await self._confirm_notice(
                            scoped, notice, review
                        )
                    if output is None and prepared.definition.background:
                        task_id = await self._background.start(
                            prepared.invocation,
                            prepared.definition.handler,
                            prepared.arguments.model_copy(deep=True),
                            scoped,
                            review,
                            contexts,
                        )
                        output = ToolOutput(
                            phase="accepted",
                            task_id=task_id,
                            data={"task_id": task_id, "state": "running"},
                        )
                    elif output is None:
                        output = await self._handle(prepared, scoped)
        except TimeoutError:
            output = (
                ToolOutput(
                    phase="not_started",
                    error=ToolError(
                        code="deadline", message="工具执行期限已到，未重试"
                    ),
                )
                if not started
                else ToolOutput(
                    phase="timeout",
                    unknown=prepared.definition.effects == "action",
                    error=ToolError(
                        code="deadline", message="工具执行期限已到，未重试"
                    ),
                )
            )
        except asyncio.CancelledError:
            output = ToolOutput(
                phase="cancelled",
                unknown=started and prepared.definition.effects == "action",
                error=ToolError(
                    code="cancelled", message="工具执行已中断，保留已知效果"
                ),
            )
            result = _execution(
                prepared,
                output,
                review=review,
                started=started,
                elapsed_ms=max(0, int((time.monotonic() - began) * 1000)),
                observations=observations,
            )
            await self._recorder.finished(result)
            raise
        finally:
            if scoped is not context:
                close_context(scoped)
            close_context(context)
        result = _execution(
            prepared,
            output,
            review=review,
            started=started,
            elapsed_ms=max(0, int((time.monotonic() - began) * 1000)),
            observations=observations,
        )
        retained = await self._recorder.finished(result)
        return retained or result

    @staticmethod
    async def _handle(prepared: _Prepared, context: ToolContext) -> ToolOutput:
        """Contain business exceptions without assuming an action had no effect."""
        try:
            output = await prepared.definition.handler(
                prepared.arguments.model_copy(deep=True), context
            )
        except RecordError, ToolRecordError:
            raise
        except Exception:  # noqa: BLE001 - stop the batch without replaying the handler.
            output = None
        if isinstance(output, ToolOutput):
            return output
        logger.error(
            "Tool {} call {} failed; no automatic retry",
            prepared.invocation.wire_name,
            prepared.invocation.call_id,
        )
        action = prepared.definition.effects == "action"
        return ToolOutput(
            phase="completed",
            unknown=action,
            error=ToolError(
                code="effect_unconfirmed" if action else "handler_failed",
                message="工具发生异常，已停止后续调用；请核对实际结果"
                if action
                else "工具读取失败",
            ),
        )
