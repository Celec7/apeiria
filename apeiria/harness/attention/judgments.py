"""Retain isolated participation requests and actual reports under attention holds."""

import asyncio
from contextvars import Context
from typing import Literal

from pydantic import Field, model_validator
from sqlalchemy import select

from apeiria.db import DbWriteGate
from apeiria.db.models import AIEventRow, AIInputRow
from apeiria.harness.attention.service import _prior
from apeiria.harness.facts.eventlog.codec import decode
from apeiria.harness.facts.eventlog.store import active_attention, append
from apeiria.harness.facts.materials import Materials, attention_owner, expire, put
from apeiria.harness.facts.runs.helpers import _assess
from apeiria.harness.personas.service import binding_current
from apeiria.harness.types import (
    JUDGMENT_FAIL_OPEN_CODES,
    HarnessError,
    InputsAssessed,
    JudgmentObserved,
    JudgmentRequested,
    Opportunity,
    PersonaChangedError,
    PreparationChangedError,
    Value,
)
from apeiria.harness.types.strictjson import strict_json
from apeiria.lifecycle import drain
from apeiria.models import GenerationRequest, GenerationResult, Image, Text, Thinking

MAX_JUDGMENT_OUTPUT = 512
MAX_JUDGMENT_TIMEOUT = 30
MAX_JUDGMENT_RESPONSE_BYTES = 4096


class _Decision(Value):
    """Accept only an actual JSON boolean and a short reason without extra plans."""

    participate: bool = Field(strict=True)
    reason: str = Field(strict=True, min_length=1, max_length=512)


def _decision(result: GenerationResult) -> _Decision:
    """Interpret only a complete assistant response containing ordinary JSON text."""
    if (
        result.finish != "complete"
        or result.message.role != "assistant"
        or any(
            not isinstance(block, (Text, Thinking)) for block in result.message.content
        )
    ):
        raise ValueError("判断输出不完整或包含非判断内容")
    text = "".join(
        block.text
        for block in result.message.content
        if isinstance(block, Text) and block.phase != "commentary"
    )
    if len(text.encode("utf-8")) > MAX_JUDGMENT_RESPONSE_BYTES:
        raise ValueError("判断输出超过大小限制")
    return _Decision.model_validate(strict_json(text))


class JudgmentReport(Value):
    """Retain actual model evidence without turning internal judgment into chat."""

    status: Literal["complete", "failed", "interrupted"]
    decision: bool | None = Field(default=None, strict=True)
    reason: str = Field(default="", max_length=512)
    code: str = Field(min_length=1, max_length=64)
    call_id: str | None = Field(default=None, min_length=1, max_length=64)
    result: GenerationResult | None = None

    @model_validator(mode="after")
    def evidence(self) -> JudgmentReport:
        """Reject an invented decision or a call ID different from the real result."""
        if self.result is not None and self.call_id not in {None, self.result.call_id}:
            raise ValueError("判断调用标识与实际模型结果不一致")
        if self.status != "complete":
            if self.decision is not None:
                raise ValueError("技术失败或取消不能冒充语义决定")
            return self
        if self.result is None:
            raise ValueError("完整判断必须有实际模型结果")
        actual = _decision(self.result)
        if self.decision != actual.participate or self.reason != actual.reason:
            raise ValueError("判断报告与实际模型输出不一致")
        return self

    @classmethod
    def from_result(cls, result: GenerationResult) -> JudgmentReport:
        """Preserve unusable output as failure rather than semantic refusal."""
        try:
            actual = _decision(result)
        except ValueError, RecursionError:
            return cls(
                status="failed",
                code="invalid_output",
                result=result,
                call_id=result.call_id,
            )
        return cls(
            status="complete",
            decision=actual.participate,
            reason=actual.reason,
            code="model_decision",
            result=result,
            call_id=result.call_id,
        )


class JudgmentRecords:
    """Own judgment material and receipts without calling models or starting work."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind the application's gate and independently scoped material reader."""
        self._gate = gate
        self.materials = Materials(gate)

    async def start(
        self,
        opportunity: Opportunity,
        request: GenerationRequest,
        *,
        prompt_version: str,
    ) -> JudgmentRequested:
        """Claim exactly one isolated request before the caller contacts Models."""
        task = asyncio.create_task(
            self._start(
                opportunity,
                GenerationRequest.model_validate(request.model_dump(mode="json")),
                prompt_version,
            ),
            context=Context(),
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await drain(task)
            raise

    async def _start(
        self,
        opportunity: Opportunity,
        request: GenerationRequest,
        prompt_version: str,
    ) -> JudgmentRequested:
        """Publish one request and its hold in the same reservation transaction."""
        if (
            request.caller != "harness"
            or request.purpose != "participation"
            or request.tools
            or request.json_schema is None
            or request.max_output_tokens is None
            or request.max_output_tokens > MAX_JUDGMENT_OUTPUT
            or request.timeout > MAX_JUDGMENT_TIMEOUT
            or tuple(message.role for message in request.messages) != ("system", "user")
            or any(
                not isinstance(block, (Text, Image))
                for message in request.messages
                for block in message.content
            )
        ):
            raise HarnessError("参与判断请求必须独立、无工具且有界")
        async with self._gate.write() as session:
            current = await active_attention(session, opportunity.channel_id)
            if current is None or current.started != opportunity.started:
                raise PreparationChangedError("关注机会已经关闭或改变")
            if not await binding_current(
                session, current.channel_id, current.started.persona
            ):
                raise PersonaChangedError("参与判断准备期间人格已改变")
            identity = current.started.assessment_id
            key = f"judgment:{identity}:request"
            existing = await session.scalar(
                select(AIEventRow.id).where(
                    AIEventRow.channel_id == current.channel_id,
                    AIEventRow.key == key,
                )
            )
            if existing is not None:
                raise PreparationChangedError("该关注机会已声明判断请求，不会重发")
            reference = await put(
                session,
                attention_owner(current.channel_id, identity),
                "judgment.request",
                request.model_dump(mode="json"),
                owner_kind="attention",
            )
            fact = JudgmentRequested(
                assessment_id=identity,
                model=request.model,
                request_ref=reference,
                prompt_version=prompt_version,
            )
            await append(session, current.channel_id, key, fact)
            return fact

    async def observe(
        self, opportunity: Opportunity, report: JudgmentReport
    ) -> JudgmentObserved:
        """Save the receipt before atomically releasing or settling its fixed inputs."""
        task = asyncio.create_task(
            self._observe(
                opportunity,
                JudgmentReport.model_validate(report.model_dump(mode="json")),
            ),
            context=Context(),
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await drain(task)
            raise

    async def _observe(
        self, opportunity: Opportunity, report: JudgmentReport
    ) -> JudgmentObserved:
        """Keep late model evidence distinct from reopening the original opportunity."""
        channel_id = opportunity.channel_id
        identity = opportunity.started.assessment_id
        async with self._gate.write() as session:
            current = await _prior(session, channel_id, identity)
            if (
                not isinstance(current, Opportunity)
                or current.started != opportunity.started
            ):
                raise PreparationChangedError("判断结果缺少对应的关注机会")
            requested = await session.scalar(
                select(AIEventRow.id).where(
                    AIEventRow.channel_id == channel_id,
                    AIEventRow.key == f"judgment:{identity}:request",
                )
            )
            if requested is None:
                raise HarnessError("判断结果缺少已持久声明的请求")
            outcome = current.outcome
            if outcome == "checking":
                ready = await session.scalar(
                    select(AIInputRow.id)
                    .where(
                        AIInputRow.channel_id == channel_id,
                        AIInputRow.status == "pending",
                        AIInputRow.ready.is_(True),
                    )
                    .limit(1)
                )
                outcome = (
                    "superseded"
                    if ready is not None
                    else "proceed"
                    if (report.status == "complete" and report.decision)
                    or (
                        report.status == "failed"
                        and report.code in JUDGMENT_FAIL_OPEN_CODES
                    )
                    else "declined"
                    if report.status == "complete"
                    else report.status
                )
            code = report.code
            if current.outcome == "checking" and not await binding_current(
                session, channel_id, current.started.persona
            ):
                outcome, code = "superseded", "persona_changed"
            reference = await put(
                session,
                attention_owner(channel_id, identity),
                "judgment.report",
                report.model_dump(mode="json"),
                owner_kind="attention",
            )
            fact = JudgmentObserved(
                assessment_id=identity,
                report_ref=reference,
                status=report.status,
                disposition=outcome,
                decision=report.decision,
                code=report.code,
                call_id=report.result.call_id if report.result else report.call_id,
            )
            await append(session, channel_id, f"judgment:{identity}:observed", fact)
            if current.outcome == "checking":
                await _assess(
                    session,
                    InputsAssessed(
                        assessment_id=identity,
                        inputs=current.started.inputs,
                        interactions=current.started.interactions,
                        generation=current.started.generation,
                        outcome=outcome,
                        code=code,
                    ),
                )
            else:
                await expire(
                    session,
                    attention_owner(channel_id, identity),
                    current.retention_at_ms,
                    owner_kind="attention",
                )
            return fact

    async def request(
        self, channel_id: int, assessment_id: str
    ) -> GenerationRequest | None:
        """Read only this opportunity's retained request, without creating new work."""
        async with self._gate.read() as session:
            row = await session.scalar(
                select(AIEventRow).where(
                    AIEventRow.channel_id == channel_id,
                    AIEventRow.key == f"judgment:{assessment_id}:request",
                )
            )
            fact = decode(row).fact if row is not None else None
        if not isinstance(fact, JudgmentRequested):
            return None
        material = await self.materials.get_attention(
            channel_id, assessment_id, fact.request_ref
        )
        if material is None:
            return None
        if material.format != "judgment.request":
            raise HarnessError("判断请求材料类型不一致")
        request = GenerationRequest.model_validate(material.value)
        if request.model != fact.model:
            raise HarnessError("判断请求与所选模型不一致")
        return request

    async def report(
        self, channel_id: int, assessment_id: str
    ) -> JudgmentReport | None:
        """Read a receipt only while its own attention hold remains valid."""
        async with self._gate.read() as session:
            row = await session.scalar(
                select(AIEventRow).where(
                    AIEventRow.channel_id == channel_id,
                    AIEventRow.key == f"judgment:{assessment_id}:observed",
                )
            )
            fact = decode(row).fact if row is not None else None
        if not isinstance(fact, JudgmentObserved):
            return None
        material = await self.materials.get_attention(
            channel_id, assessment_id, fact.report_ref
        )
        if material is None:
            return None
        if material.format != "judgment.report":
            raise HarnessError("判断结果材料类型不一致")
        report = JudgmentReport.model_validate(material.value)
        call_id = report.result.call_id if report.result else report.call_id
        if (report.status, report.decision, report.code, call_id) != (
            fact.status,
            fact.decision,
            fact.code,
            fact.call_id,
        ):
            raise HarnessError("判断结果材料与事实不一致")
        return report
