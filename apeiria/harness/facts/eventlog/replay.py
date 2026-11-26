"""Replay retained Harness facts into one validated channel state machine."""

import math

from apeiria.harness.types import (
    JUDGMENT_FAIL_OPEN_CODES,
    AIEvent,
    AttentionConfiguration,
    AttentionConfigured,
    AttentionPacing,
    AttentionStarted,
    BatchRejected,
    CallInfo,
    ContextChanged,
    ContextCommitted,
    ContextCompacted,
    ConversationContext,
    DeliveryObserved,
    EventCheckpoint,
    Fact,
    HarnessError,
    Input,
    InputAccepted,
    InputsAssessed,
    InputsInvalidated,
    InputsStopped,
    InteractionAccepted,
    InteractionInput,
    JudgmentObserved,
    JudgmentRequested,
    Opportunity,
    OutboundRequested,
    Run,
    RunContext,
    RunEnded,
    RunStarted,
    RunSteered,
    StepFailed,
    StepFinished,
    StepStarted,
    ToolFinished,
    ToolReviewed,
    ToolStarted,
    ToolTaskCompleted,
    ToolTaskStarted,
    WatchdogObserved,
    WatchdogRequested,
)


class _Replay:
    """Validate the small admission/run state machine, never execute effects."""

    def __init__(self, channel_id: int) -> None:
        """Prepare independent state for one channel's retained fact prefix."""
        self.channel_id = channel_id
        self.inputs: dict[int, Input] = {}
        self.interaction_inputs: dict[int, InteractionInput] = {}
        self.attention = AttentionConfiguration(channel_id=channel_id)
        self.stopped_before_seq = 0
        self.input_retention_at_ms: dict[int, int] = {}
        self.interaction_retention_at_ms: dict[int, int] = {}
        self.opportunities: dict[str, Opportunity] = {}
        self.attending: str | None = None
        self.attention_activity: dict[str, int] = {}
        self.judgment_requests: dict[str, JudgmentRequested] = {}
        self.judgment_observations: dict[str, JudgmentObserved] = {}
        self.watchdog_requests: dict[str, WatchdogRequested] = {}
        self.watchdog_observations: dict[str, WatchdogObserved] = {}
        self.runs: dict[str, Run] = {}
        self.run_starts: dict[str, RunStarted] = {}
        self.task_ids: set[str] = set()
        self.active: str | None = None
        self.last_id = 0
        self.steps: dict[str, StepStarted] = {}
        self.outputs: dict[str, StepFinished | StepFailed] = {}
        self.models: dict[str, str] = {}
        self.batches: dict[str, str] = {}
        self.remaining: dict[str, list[CallInfo]] = {}
        self.reviews: dict[tuple[str, str], ToolReviewed] = {}
        self.tools: dict[str, ToolStarted] = {}
        self.tool_tasks: dict[str, ToolTaskStarted] = {}
        self.tool_task_results: dict[str, ToolTaskCompleted] = {}
        self.tool_task_consumed: dict[str, str] = {}
        self.outbounds: dict[str, OutboundRequested] = {}
        self.deliveries: dict[str, str] = {}
        self.last_sent_at_ms: int | None = None
        self.activity: dict[str, int] = {}
        self.context = ConversationContext(channel_id=channel_id)
        self.last_pacing: AttentionPacing | None = None

    @classmethod
    def from_checkpoint(cls, checkpoint: EventCheckpoint) -> _Replay:
        """Seed only the current channel controls retained beyond the event window."""
        state = cls(checkpoint.channel_id)
        state.attention = checkpoint.attention
        if checkpoint.context is not None:
            state.context = checkpoint.context
        state.stopped_before_seq = checkpoint.stopped_before_seq
        state.last_id = checkpoint.through_event_id
        state.last_pacing = checkpoint.pacing
        state.last_sent_at_ms = checkpoint.last_sent_at_ms
        return state

    def checkpoint(self, through_seq: int) -> EventCheckpoint:
        """Reduce an expired prefix to its current context, policy and pacing root."""
        if self.active is not None or self.attending is not None:
            reason = "活动执行或参与判断未结算，不能压缩 AI 事件"
            raise HarnessError(reason)
        if any(value.status != "settled" for value in self.inputs.values()) or any(
            value.status != "settled" for value in self.interaction_inputs.values()
        ):
            reason = "待处理触发尚未结算，不能压缩 AI 事件"
            raise HarnessError(reason)
        if self.runs and any(run.status == "running" for run in self.runs.values()):
            reason = "运行中执行不能进入 AI 事件检查点"
            raise HarnessError(reason)
        return EventCheckpoint(
            channel_id=self.channel_id,
            through_seq=through_seq,
            through_event_id=self.last_id,
            attention=self.attention,
            context=self.context if self.context.revision else None,
            stopped_before_seq=self.stopped_before_seq,
            pacing=self.last_pacing,
            last_sent_at_ms=self.last_sent_at_ms,
        )

    def apply(self, event: AIEvent) -> None:  # noqa: C901, PLR0912 - typed dispatch.
        """Reject inconsistent identity or transitions before changing state."""
        if event.channel_id != self.channel_id or event.id <= self.last_id:
            reason = "AI 事件会话或全局标识顺序无效"
            raise HarnessError(reason)
        fact = event.fact
        if isinstance(fact, InputAccepted):
            self._accept(event, fact)
        elif isinstance(fact, InteractionAccepted):
            self._accept_interaction(event, fact)
        elif isinstance(fact, InputsAssessed):
            self._assessed(event, fact)
        elif isinstance(fact, InputsInvalidated):
            self._invalidated(event, fact)
        elif isinstance(fact, AttentionConfigured):
            if fact.revision != self.attention.revision + 1:
                raise HarnessError("会话参与配置的版本序列无效")
            self.attention = AttentionConfiguration(
                channel_id=self.channel_id,
                revision=fact.revision,
                overrides=fact.overrides,
            )
        elif isinstance(fact, AttentionStarted):
            self._attention(event, fact)
        elif isinstance(fact, JudgmentRequested):
            self._judgment_requested(event, fact)
        elif isinstance(fact, JudgmentObserved):
            self._judgment_observed(event, fact)
        elif isinstance(fact, WatchdogRequested):
            self._watchdog_requested(fact)
        elif isinstance(fact, WatchdogObserved):
            self._watchdog_observed(fact)
        elif isinstance(fact, InputsStopped):
            self._stop_inputs(event, fact)
        elif isinstance(fact, RunStarted):
            self._start(event, fact)
        elif isinstance(fact, RunSteered):
            self._steer(fact)
        elif isinstance(fact, RunEnded):
            self._end(event, fact)
        elif isinstance(fact, ContextChanged):
            self._context_changed(event, fact)
        elif isinstance(fact, ContextCommitted):
            self._context(fact)
        elif isinstance(fact, ContextCompacted):
            self._context_compacted(fact)
        else:
            self._execution(event, fact)
        run_id = getattr(fact, "run_id", None)
        if run_id is not None and self.runs[run_id].status == "running":
            self.activity[run_id] = event.created_at_ms
        self.last_id = event.id

    def _stop_inputs(self, event: AIEvent, fact: InputsStopped) -> None:
        """Settle pending trigger refs through a durable Messaging boundary."""
        if fact.boundary.channel_id != self.channel_id or self.attending is not None:
            reason = "AI 停止边界与会话不匹配"
            raise HarnessError(reason)
        self.stopped_before_seq = max(self.stopped_before_seq, fact.boundary.seq)
        for identity, value in tuple(self.inputs.items()):
            if (
                value.status == "pending"
                and value.reference.seq <= self.stopped_before_seq
            ):
                self.inputs[identity] = value.model_copy(update={"status": "settled"})
                self.input_retention_at_ms[identity] = event.created_at_ms

    def _accept(self, event: AIEvent, fact: InputAccepted) -> None:
        """Record one trigger, applying prior reset and stop admission cutoffs."""
        if (
            fact.reference.channel_id != self.channel_id
            or fact.reference.id in self.inputs
            or (fact.cue == "direct" and not fact.ready)
            or (fact.cue != "direct" and fact.ready and self.active is None)
        ):
            reason = "AI 输入事实会话不匹配或重复接纳"
            raise HarnessError(reason)
        cutoff = max(self.context.discard_before_seq, self.stopped_before_seq)
        self.inputs[fact.reference.id] = Input(
            reference=fact.reference,
            accepted_seq=event.seq,
            status="settled" if fact.reference.seq <= cutoff else "pending",
            cue=fact.cue,
            ready=fact.ready,
            prefix=fact.prefix,
        )
        if fact.reference.seq <= cutoff:
            self.input_retention_at_ms[fact.reference.id] = event.created_at_ms

    def _accept_interaction(self, event: AIEvent, fact: InteractionAccepted) -> None:
        """Record an interaction trigger without assigning it a message sequence."""
        reference = fact.reference
        if (
            reference.channel_id != self.channel_id
            or reference.id in self.interaction_inputs
        ):
            reason = "AI 互动触发会话不匹配或重复接纳"
            raise HarnessError(reason)
        self.interaction_inputs[reference.id] = InteractionInput(
            reference=reference,
            accepted_seq=event.seq,
            status="pending",
            ready=False,
        )

    def _assessed(self, event: AIEvent, fact: InputsAssessed) -> None:  # noqa: C901, PLR0912 - one replay transition validates both trigger owners.
        """Apply one participation result only to its exact unexamined references."""
        if (
            (self.attending is not None and self.attending != fact.assessment_id)
            or fact.generation != self.context.generation
            or any(
                reference.channel_id != self.channel_id
                for reference in (*fact.inputs, *fact.interactions)
            )
        ):
            reason = "参与判断批次或上下文版本无效"
            raise HarnessError(reason)
        opportunity = self.opportunities.get(fact.assessment_id)
        if opportunity is not None and (
            opportunity.outcome != "checking"
            or opportunity.started.inputs != fact.inputs
            or opportunity.started.interactions != fact.interactions
        ):
            reason = "参与判断结果与已预留机会不一致"
            raise HarnessError(reason)
        observed = self.judgment_observations.get(fact.assessment_id)
        if observed is not None and observed.disposition != fact.outcome:
            raise HarnessError("输入处分与判断结果的实际处理不一致")
        if fact.assessment_id in self.judgment_requests and fact.outcome in {
            "proceed",
            "declined",
        }:
            observed = self.judgment_observations.get(fact.assessment_id)
            allowed = (
                observed is not None
                and observed.disposition == fact.outcome
                and (
                    (
                        fact.outcome == "proceed"
                        and (
                            (
                                observed.status == "complete"
                                and observed.decision is True
                            )
                            or (
                                observed.status == "failed"
                                and observed.code in JUDGMENT_FAIL_OPEN_CODES
                            )
                        )
                    )
                    or (
                        fact.outcome == "declined"
                        and observed.status == "complete"
                        and observed.decision is False
                    )
                )
            )
            if not allowed:
                raise HarnessError("输入处分与持久判断不一致")
        for reference in fact.inputs:
            value = self.inputs.get(reference.id)
            if (
                value is None
                or value.reference != reference
                or value.status != "pending"
                or value.ready
            ):
                reason = "参与判断包含未接纳、已判断或已处理的输入"
                raise HarnessError(reason)
        for reference in fact.interactions:
            value = self.interaction_inputs.get(reference.id)
            if (
                value is None
                or value.reference != reference
                or value.status != "pending"
                or value.ready
            ):
                reason = "参与判断包含未接纳、已判断或已处理的互动"
                raise HarnessError(reason)
        for reference in fact.inputs:
            value = self.inputs[reference.id]
            self.inputs[reference.id] = value.model_copy(
                update={
                    "assessment_id": fact.assessment_id,
                    "ready": fact.outcome == "proceed",
                    "status": "pending" if fact.outcome == "proceed" else "settled",
                }
            )
            if fact.outcome != "proceed":
                self.input_retention_at_ms[reference.id] = event.created_at_ms
        for reference in fact.interactions:
            value = self.interaction_inputs[reference.id]
            self.interaction_inputs[reference.id] = value.model_copy(
                update={
                    "assessment_id": fact.assessment_id,
                    "ready": fact.outcome == "proceed",
                    "status": "pending" if fact.outcome == "proceed" else "settled",
                }
            )
            if fact.outcome != "proceed":
                self.interaction_retention_at_ms[reference.id] = event.created_at_ms
        if opportunity is not None:
            retention = (
                self.attention_activity[fact.assessment_id]
                if fact.outcome == "interrupted" and fact.code == "recovery"
                else event.created_at_ms
            )
            self.opportunities[fact.assessment_id] = opportunity.model_copy(
                update={
                    "outcome": fact.outcome,
                    "ended_at_ms": event.created_at_ms,
                    "retention_at_ms": retention,
                }
            )
            self.attending = None

    def _invalidated(self, event: AIEvent, fact: InputsInvalidated) -> None:
        """Withdraw only unused inputs released by the referenced bound opportunity."""
        opportunity = self.opportunities.get(fact.assessment_id)
        if (
            opportunity is None
            or opportunity.outcome != "proceed"
            or opportunity.started.persona is None
            or len({ref.id for ref in fact.inputs}) != len(fact.inputs)
            or not set(fact.inputs).issubset(opportunity.started.inputs)
        ):
            raise HarnessError("失效处分缺少已放行的关注机会")
        unused = {
            value.reference
            for value in self.inputs.values()
            if value.assessment_id == fact.assessment_id
            and value.status == "pending"
            and value.ready
        }
        unused_interactions = {
            value.reference
            for value in self.interaction_inputs.values()
            if value.assessment_id == fact.assessment_id
            and value.status == "pending"
            and value.ready
        }
        if set(fact.inputs) != unused or set(fact.interactions) != unused_interactions:
            raise HarnessError("失效处分必须结算该机会的全部未使用放行触发")
        for reference in fact.inputs:
            self.inputs[reference.id] = self.inputs[reference.id].model_copy(
                update={"status": "settled", "ready": False}
            )
            self.input_retention_at_ms[reference.id] = event.created_at_ms
        for reference in fact.interactions:
            self.interaction_inputs[reference.id] = self.interaction_inputs[
                reference.id
            ].model_copy(update={"status": "settled", "ready": False})
            self.interaction_retention_at_ms[reference.id] = event.created_at_ms

    def _verify_approval(
        self, value: Input | InteractionInput, context: RunContext
    ) -> None:
        """Reject formal use of a bound approval under different instructions."""
        opportunity = self.opportunities.get(value.assessment_id or "")
        if (
            opportunity is not None
            and opportunity.started.persona is not None
            and not opportunity.started.persona.matches(context)
        ):
            raise HarnessError("正式执行与参与判断的人格快照不一致")

    def _attention(self, event: AIEvent, fact: AttentionStarted) -> None:
        """Reserve only pending input and validate conservation of attention credit."""
        if (
            self.active is not None
            or self.attending is not None
            or fact.assessment_id in self.opportunities
            or fact.generation != self.context.generation
            or (
                fact.persona is not None
                and fact.persona.binding != self.context.persona_id
            )
            or len({ref.id for ref in fact.inputs}) != len(fact.inputs)
            or len({ref.id for ref in fact.interactions}) != len(fact.interactions)
            or any(ref.channel_id != self.channel_id for ref in fact.interactions)
        ):
            raise HarnessError("关注机会重复或会话状态已改变")
        if (
            fact.policy_revision != self.attention.revision
            or fact.policy != self.attention.overrides.apply(fact.defaults)
        ):
            raise HarnessError("关注机会与当前会话参与配置不一致")
        values = [self.inputs.get(ref.id) for ref in fact.inputs]
        if any(
            value is None
            or value.reference != ref
            or value.status != "pending"
            or value.ready
            for ref, value in zip(fact.inputs, values, strict=True)
        ):
            raise HarnessError("关注机会包含无效输入")
        interaction_values = [
            self.interaction_inputs.get(ref.id) for ref in fact.interactions
        ]
        if any(
            value is None
            or value.reference != ref
            or value.status != "pending"
            or value.ready
            for ref, value in zip(fact.interactions, interaction_values, strict=True)
        ):
            raise HarnessError("关注机会包含无效互动")
        charged = not fact.interactions and not any(
            value.cue == "addressed" for value in values if value
        )
        previous = self.last_pacing
        if (
            (charged and (not fact.policy.proactive or not fact.policy.talkativeness))
            or (
                previous is not None
                and max(0, event.created_at_ms - previous.refilled_at_ms)
                < fact.policy.minimum_interval_seconds * 1000
            )
            or (
                charged
                and self.last_sent_at_ms is not None
                and max(0, event.created_at_ms - self.last_sent_at_ms)
                < fact.policy.reply_cooldown_seconds * 1000
            )
        ):
            raise HarnessError("关注机会绕过参与开关或冷却")
        balance = float(fact.capacity)
        refilled = event.created_at_ms
        if previous is not None:
            refilled = max(event.created_at_ms, previous.refilled_at_ms)
            balance = min(
                fact.capacity,
                previous.balance
                + max(0, event.created_at_ms - previous.refilled_at_ms)
                / fact.refill_interval_ms,
            )
        if (
            fact.charged != charged
            or fact.capacity != fact.policy.capacity
            or fact.refilled_at_ms != refilled
            or (charged and balance < 1)
            or not math.isclose(fact.balance, balance - int(charged), abs_tol=1e-9)
        ):
            raise HarnessError("关注额度事实不守恒")
        self.opportunities[fact.assessment_id] = Opportunity(
            channel_id=self.channel_id, started=fact, started_at_ms=event.created_at_ms
        )
        self.last_pacing = AttentionPacing(
            balance=fact.balance,
            capacity=fact.capacity,
            refilled_at_ms=fact.refilled_at_ms,
            refill_interval_ms=fact.refill_interval_ms,
        )
        self.attending = fact.assessment_id
        self.attention_activity[fact.assessment_id] = event.created_at_ms

    def _judgment_requested(self, event: AIEvent, fact: JudgmentRequested) -> None:
        """Permit one model request only inside its open attention reservation."""
        if (
            self.attending != fact.assessment_id
            or fact.assessment_id in self.judgment_requests
        ):
            raise HarnessError("判断请求缺少在途机会或已经声明")
        self.judgment_requests[fact.assessment_id] = fact
        self.attention_activity[fact.assessment_id] = event.created_at_ms

    def _judgment_observed(self, event: AIEvent, fact: JudgmentObserved) -> None:
        """Retain a real receipt without reopening input or extending old retention."""
        if (
            fact.assessment_id not in self.judgment_requests
            or fact.assessment_id in self.judgment_observations
            or (
                fact.status == "complete"
                and (fact.decision is None or fact.call_id is None)
            )
            or (fact.status != "complete" and fact.decision is not None)
        ):
            raise HarnessError("判断结果缺少对应请求或包含冲突决定")
        opportunity = self.opportunities[fact.assessment_id]
        if opportunity.outcome not in {"checking", fact.disposition}:
            raise HarnessError("迟到判断不能改变既有输入处分")
        self.judgment_observations[fact.assessment_id] = fact
        if self.attending == fact.assessment_id:
            self.attention_activity[fact.assessment_id] = event.created_at_ms

    def _watchdog_requested(self, fact: WatchdogRequested) -> None:
        """Bind one monitor request to an existing step and current generation."""
        run = self.runs.get(fact.run_id)
        step = self.steps.get(fact.step_id)
        if (
            run is None
            or run.status != "running"
            or step is None
            or step.run_id != fact.run_id
            or run.context.generation != fact.generation
            or fact.assessment_id in self.watchdog_requests
        ):
            raise HarnessError("监督请求与当前执行或上下文代次不匹配")
        self.watchdog_requests[fact.assessment_id] = fact

    def _watchdog_observed(self, fact: WatchdogObserved) -> None:
        """Accept one actual result for a current-generation monitor request."""
        request = self.watchdog_requests.get(fact.assessment_id)
        if (
            request is None
            or request.run_id != fact.run_id
            or request.generation != fact.generation
            or fact.assessment_id in self.watchdog_observations
        ):
            raise HarnessError("监督结果没有唯一对应的当前请求")
        self.watchdog_observations[fact.assessment_id] = fact

    def _start(self, event: AIEvent, fact: RunStarted) -> None:
        """Claim only accepted pending references, once per running channel."""
        if (
            self.active is not None
            or self.attending is not None
            or fact.run_id in self.runs
            or len({ref.id for ref in fact.inputs}) != len(fact.inputs)
            or len({ref.id for ref in fact.interactions}) != len(fact.interactions)
            or any(ref.channel_id != self.channel_id for ref in fact.interactions)
            or len({task.id for task in fact.tasks}) != len(fact.tasks)
            or any(task.channel_id != self.channel_id for task in fact.tasks)
            or any(task.id in self.task_ids for task in fact.tasks)
            or fact.context.mode != self.context.mode
            or fact.context.generation != self.context.generation
            or fact.context.context_revision != self.context.revision
            or fact.context.context_turn_count != len(self.context.turns)
            or fact.context.cursor_id != self.context.cursor_id
            or fact.context.cursor_seq != self.context.cursor_seq
            or fact.context.discard_before_seq != self.context.discard_before_seq
            or fact.context.persona_binding != self.context.persona_id
        ):
            reason = "AI 执行事实存在重复执行或重复输入"
            raise HarnessError(reason)
        for reference in fact.inputs:
            value = self.inputs.get(reference.id)
            if (
                value is None
                or value.reference != reference
                or value.status != "pending"
                or not value.ready
            ):
                reason = "AI 执行认领了未接纳、已认领或身份不一致的输入"
                raise HarnessError(reason)
        for reference in fact.interactions:
            value = self.interaction_inputs.get(reference.id)
            if (
                value is None
                or value.reference != reference
                or value.status != "pending"
                or not value.ready
            ):
                reason = "AI 执行认领了未接纳、已认领或身份不一致的互动"
                raise HarnessError(reason)
        for reference in fact.inputs:
            self._verify_approval(self.inputs[reference.id], fact.context)
        for reference in fact.interactions:
            self._verify_approval(self.interaction_inputs[reference.id], fact.context)
        self.run_starts[fact.run_id] = fact
        self.runs[fact.run_id] = Run(
            id=fact.run_id,
            channel_id=self.channel_id,
            context=fact.context,
            inputs=fact.inputs,
            interactions=fact.interactions,
            tasks=fact.tasks,
            status="running",
            started_at_ms=event.created_at_ms,
        )
        for reference in fact.inputs:
            self.inputs[reference.id] = self.inputs[reference.id].model_copy(
                update={"status": "claimed", "run_id": fact.run_id}
            )
        for reference in fact.interactions:
            self.interaction_inputs[reference.id] = self.interaction_inputs[
                reference.id
            ].model_copy(update={"status": "claimed", "run_id": fact.run_id})
        self.task_ids.update(task.id for task in fact.tasks)
        self.active = fact.run_id

    def _end(self, event: AIEvent, fact: RunEnded) -> None:
        """Close only the active run and the inputs that it actually claimed."""
        run = self.runs.get(fact.run_id)
        if self.active != fact.run_id or run is None or run.status != "running":
            reason = "AI 执行终态没有对应的活动执行"
            raise HarnessError(reason)
        if fact.outcome in {"finished", "silent"} and (
            fact.run_id in self.models
            or fact.run_id in self.batches
            or fact.run_id in self.tools
            or any(run_id == fact.run_id for run_id, _ in self.reviews)
        ):
            reason = "AI 执行仍有未闭合的模型或工具步骤，不能正常结束"
            raise HarnessError(reason)
        retention_at_ms = (
            self.activity[fact.run_id]
            if fact.outcome == "interrupted"
            else event.created_at_ms
        )
        if fact.retention_at_ms is not None and fact.retention_at_ms != retention_at_ms:
            reason = "AI 终态保留年龄与持久活动事实不一致"
            raise HarnessError(reason)
        self.runs[fact.run_id] = run.model_copy(
            update={
                "status": fact.outcome,
                "ended_at_ms": event.created_at_ms,
                "retention_at_ms": retention_at_ms,
            }
        )
        for reference in run.inputs:
            self.inputs[reference.id] = self.inputs[reference.id].model_copy(
                update={"status": "settled", "run_id": fact.run_id}
            )
            self.input_retention_at_ms[reference.id] = retention_at_ms
        for reference in run.interactions:
            self.interaction_inputs[reference.id] = self.interaction_inputs[
                reference.id
            ].model_copy(update={"status": "settled", "run_id": fact.run_id})
            self.interaction_retention_at_ms[reference.id] = retention_at_ms
        self.active = None

    def _steer(self, fact: RunSteered) -> None:
        """Claim new pending messages for the one active run without restarting it."""
        run = self.runs.get(fact.run_id)
        identities = tuple(reference.id for reference in fact.inputs)
        if (
            self.active != fact.run_id
            or run is None
            or run.status != "running"
            or (not identities and not fact.tasks)
            or len(set(identities)) != len(identities)
            or set(identities) & {reference.id for reference in run.inputs}
            or len({task.id for task in fact.tasks}) != len(fact.tasks)
            or any(task.channel_id != self.channel_id for task in fact.tasks)
            or any(
                task.id in self.task_ids or task.id in {item.id for item in run.tasks}
                for task in fact.tasks
            )
            or any(reference.channel_id != self.channel_id for reference in fact.inputs)
        ):
            reason = "steer 输入与活动执行或会话不一致"
            raise HarnessError(reason)
        for reference in fact.inputs:
            value = self.inputs.get(reference.id)
            if (
                value is None
                or value.reference != reference
                or value.status != "pending"
                or not value.ready
            ):
                reason = "steer 认领了未接纳、已认领或身份不一致的输入"
                raise HarnessError(reason)
        for reference in fact.inputs:
            self._verify_approval(self.inputs[reference.id], run.context)
        self.runs[fact.run_id] = run.model_copy(
            update={
                "inputs": (*run.inputs, *fact.inputs),
                "tasks": (*run.tasks, *fact.tasks),
            }
        )
        for reference in fact.inputs:
            self.inputs[reference.id] = self.inputs[reference.id].model_copy(
                update={"status": "claimed", "run_id": fact.run_id}
            )
        self.task_ids.update(task.id for task in fact.tasks)

    def _context(self, fact: ContextCommitted) -> None:
        """Accept context advancement only from the current run and revision."""
        run = self.runs.get(fact.run_id)
        source_ids = tuple(source.id for source in fact.turn_sources)
        represented_ids = tuple(reference.id for reference in fact.represented)
        if (
            self.active != fact.run_id
            or run is None
            or run.status != "running"
            or fact.generation != self.context.generation
            or fact.revision != self.context.revision + 1
            or fact.keep_count > len(self.context.turns)
            or fact.ordinal != fact.keep_count + 1
            or fact.mode != run.context.mode
            or fact.generation != run.context.generation
            or fact.cursor_id < self.context.cursor_id
            or fact.cursor_seq < self.context.cursor_seq
            or any(source.channel_id != self.channel_id for source in fact.turn_sources)
            or len(set(source_ids)) != len(source_ids)
            or any(
                (source.id > fact.cursor_id or source.seq > fact.cursor_seq)
                and source not in fact.represented
                for source in fact.turn_sources
            )
            or any(
                reference.channel_id != self.channel_id
                for reference in fact.represented
            )
            or len(set(represented_ids)) != len(represented_ids)
        ):
            reason = "AI 上下文事实与活动执行或版本不一致"
            raise HarnessError(reason)
        self.context = ConversationContext(
            channel_id=self.channel_id,
            mode=fact.mode,
            generation=fact.generation,
            revision=fact.revision,
            cursor_id=fact.cursor_id,
            cursor_seq=fact.cursor_seq,
            persona_id=self.context.persona_id,
            discard_before_seq=self.context.discard_before_seq,
            turns=(*self.context.turns[: fact.keep_count], fact.turn_ref),
            represented=fact.represented,
            outbound_ids=fact.outbound_ids,
            turn_sources=(
                *self.context.turn_sources[: fact.keep_count],
                fact.turn_sources,
            ),
        )

    def _context_compacted(self, fact: ContextCompacted) -> None:
        """Replace only the exact idle session context named by the control fact."""
        source_ids = tuple(source.id for source in fact.turn_sources)
        if (
            self.active is not None
            or self.attending is not None
            or self.context.mode != "session"
            or fact.generation != self.context.generation
            or fact.revision != self.context.revision + 1
            or fact.previous_turns != self.context.turns
            or fact.keep_count > len(fact.previous_turns)
            or fact.boundary.channel_id != self.channel_id
            or fact.cursor_id < max(self.context.cursor_id, fact.boundary.id)
            or fact.cursor_seq < max(self.context.cursor_seq, fact.boundary.seq)
            or any(source.channel_id != self.channel_id for source in fact.turn_sources)
            or len(set(source_ids)) != len(source_ids)
        ):
            raise HarnessError("上下文压缩事实与当前会话代次或来源不一致")
        previous_sources = {
            source.id
            for sources in self.context.turn_sources[: fact.keep_count]
            for source in sources
        }
        if not previous_sources.issubset(set(source_ids)):
            raise HarnessError("上下文压缩不能丢弃既有来源引用")
        self.context = self.context.model_copy(
            update={
                "revision": fact.revision,
                "cursor_id": fact.cursor_id,
                "cursor_seq": fact.cursor_seq,
                "turns": (fact.turn_ref,),
                "turn_sources": (fact.turn_sources,),
            }
        )

    def _context_changed(self, event: AIEvent, fact: ContextChanged) -> None:
        """Apply a context boundary only between settled conversation runs."""
        if (
            self.active is not None
            or self.attending is not None
            or (fact.reason != "mode" and fact.mode != self.context.mode)
            or (fact.reason == "mode" and fact.mode == self.context.mode)
            or fact.generation != self.context.generation + 1
            or fact.revision != self.context.revision + 1
            or fact.boundary.channel_id != self.channel_id
            or fact.cursor_id < max(self.context.cursor_id, fact.boundary.id)
            or fact.cursor_seq < max(self.context.cursor_seq, fact.boundary.seq)
            or fact.discard_before_seq < self.context.discard_before_seq
            or (
                fact.reason == "reset"
                and (
                    fact.mode != "session"
                    or fact.persona_id != self.context.persona_id
                    or fact.discard_before_seq != fact.cursor_seq
                )
            )
            or (
                fact.reason == "persona"
                and (
                    fact.persona_id == self.context.persona_id
                    or fact.discard_before_seq != self.context.discard_before_seq
                )
            )
            or (
                fact.reason == "mode"
                and (
                    fact.persona_id != self.context.persona_id
                    or fact.discard_before_seq != self.context.discard_before_seq
                )
            )
        ):
            reason = "会话控制事实与当前模式、边界或版本不一致"
            raise HarnessError(reason)
        for identity, value in tuple(self.inputs.items()):
            if (
                value.status == "pending"
                and value.reference.seq <= fact.discard_before_seq
            ):
                self.inputs[identity] = value.model_copy(
                    update={"status": "settled", "run_id": None}
                )
                self.input_retention_at_ms[identity] = event.created_at_ms
        self.context = ConversationContext(
            channel_id=self.channel_id,
            mode=fact.mode,
            generation=fact.generation,
            revision=fact.revision,
            cursor_id=fact.cursor_id,
            cursor_seq=fact.cursor_seq,
            persona_id=fact.persona_id,
            discard_before_seq=fact.discard_before_seq,
        )

    def _execution(  # noqa: C901 - closed dispatch over explicit fact variants.
        self, event: AIEvent, fact: Fact
    ) -> None:
        """Dispatch only explicit known execution facts to their state checks."""
        run_id = getattr(fact, "run_id", None)
        if run_id not in self.runs:
            reason = "AI 步骤事实缺少所属执行"
            raise HarnessError(reason)
        if (
            not isinstance(fact, (DeliveryObserved, ToolTaskCompleted))
            and self.runs[run_id].status != "running"
        ):
            reason = "已经结束的 AI 执行不能继续生成或启动工具"
            raise HarnessError(reason)
        if isinstance(fact, StepStarted):
            self._step_start(fact)
        elif isinstance(fact, (StepFinished, StepFailed)):
            self._step_end(fact)
        elif isinstance(fact, ToolTaskStarted):
            self._tool_task_start(fact)
        elif isinstance(fact, ToolTaskCompleted):
            self._tool_task_finish(fact)
        elif isinstance(fact, (ToolReviewed, ToolStarted, ToolFinished, BatchRejected)):
            self._tool(fact)
        elif isinstance(fact, OutboundRequested):
            tool = self.tools.get(run_id)
            if (
                tool is None
                or tool.step_id != fact.step_id
                or tool.call_id != fact.call_id
                or tool.tool.effects != "action"
                or fact.outbound_id in self.outbounds
            ):
                reason = "投递意图没有对应的活动行动工具或标识重复"
                raise HarnessError(reason)
            self.outbounds[fact.outbound_id] = fact
        elif isinstance(fact, DeliveryObserved):
            self._delivery(event, fact)

    def _step_start(self, fact: StepStarted) -> None:
        """Start one model step only after the previous tool batch is closed."""
        run = self.runs.get(fact.run_id)
        if (
            fact.step_id in self.steps
            or fact.run_id in self.models
            or fact.run_id in self.batches
            or fact.run_id in self.tools
            or run is None
            or fact.interaction_sources != run.interactions
        ):
            reason = "AI 模型步骤重复或前一步尚未闭合"
            raise HarnessError(reason)
        if any(ref.channel_id != self.channel_id for ref in fact.sources):
            reason = "AI 模型输入来源不属于当前会话"
            raise HarnessError(reason)
        if any(ref.channel_id != self.channel_id for ref in fact.interaction_sources):
            reason = "AI 模型互动来源不属于当前会话"
            raise HarnessError(reason)
        if len(set(fact.tool_tasks)) != len(fact.tool_tasks) or any(
            task_id not in self.tool_task_results
            or task_id in self.tool_task_consumed
            or self.tool_tasks[task_id].run_id != fact.run_id
            for task_id in fact.tool_tasks
        ):
            raise HarnessError("模型步骤重复消费或越权引用后台任务结果")
        for task_id in fact.tool_tasks:
            self.tool_task_consumed[task_id] = fact.step_id
        self.steps[fact.step_id] = fact
        self.models[fact.run_id] = fact.step_id

    def _tool_task_start(self, fact: ToolTaskStarted) -> None:
        """Bind a background read to its currently executing declared tool."""
        active = self.tools.get(fact.run_id)
        run = self.runs.get(fact.run_id)
        if (
            active is None
            or run is None
            or active.step_id != fact.step_id
            or active.call_id != fact.call_id
            or active.tool != fact.tool
            or not fact.tool.background
            or active.invocation_ref != fact.invocation_ref
            or (
                fact.tool.effects == "action"
                and (
                    (review := self.reviews.get((fact.step_id, fact.call_id))) is None
                    or review.decision != "allow"
                    or review.material_ref != fact.review_ref
                )
            )
            or (fact.tool.effects == "read" and fact.review_ref is not None)
            or fact.generation != run.context.generation
            or fact.task_id in self.tool_tasks
            or not fact.sources
            or any(source.channel_id != self.channel_id for source in fact.sources)
        ):
            raise HarnessError("后台任务声明与当前工具不匹配")
        self.tool_tasks[fact.task_id] = fact

    def _tool_task_finish(self, fact: ToolTaskCompleted) -> None:
        """Settle a declared background task once, including after its Run ends."""
        started = self.tool_tasks.get(fact.task_id)
        if (
            started is None
            or (started.run_id, started.step_id, started.call_id)
            != (fact.run_id, fact.step_id, fact.call_id)
            or fact.task_id in self.tool_task_results
        ):
            raise HarnessError("后台任务结果没有唯一对应的声明")
        self.tool_task_results[fact.task_id] = fact

    def _step_end(self, fact: StepFinished | StepFailed) -> None:
        """Settle only the active model step, retaining raw invalid outputs as facts."""
        if self.models.get(fact.run_id) != fact.step_id or fact.step_id in self.outputs:
            reason = "模型步骤结果没有对应的活动调用"
            raise HarnessError(reason)
        self.models.pop(fact.run_id)
        self.outputs[fact.step_id] = fact
        if isinstance(fact, StepFinished) and fact.calls:
            self.batches[fact.run_id] = fact.step_id
            self.remaining[fact.step_id] = list(fact.calls)

    def _tool(
        self,
        fact: ToolReviewed | ToolStarted | ToolFinished | BatchRejected,
    ) -> None:
        """Pair ordered tool intents and outcomes without executing their contents."""
        if self.batches.get(fact.run_id) != fact.step_id:
            reason = "工具事实没有对应的模型调用批次"
            raise HarnessError(reason)
        pending = self.remaining[fact.step_id]
        if isinstance(fact, BatchRejected):
            output = self.outputs[fact.step_id]
            if (
                fact.run_id in self.tools
                or any(step_id == fact.step_id for step_id, _ in self.reviews)
                or not isinstance(output, StepFinished)
                or len(pending) != len(output.calls)
            ):
                reason = "已经执行的工具批次不能标为整批未执行"
                raise HarnessError(reason)
            pending.clear()
            self.batches.pop(fact.run_id)
            return
        self._match_tool(fact, pending)
        review_key = (fact.step_id, fact.call_id)
        review = self.reviews.get(review_key)
        if isinstance(fact, ToolReviewed):
            self._review_tool(fact, review_key, review)
        elif isinstance(fact, ToolStarted):
            self._start_tool(fact, review)
        else:
            self._finish_tool(fact, review_key, review, pending)

    def _match_tool(
        self, fact: ToolReviewed | ToolStarted | ToolFinished, pending: list[CallInfo]
    ) -> None:
        """Require the next tool fact to match its original call and declaration."""
        if (
            not pending
            or pending[0].id != fact.call_id
            or pending[0].name != fact.tool.wire_name
            or fact.tool not in self.steps[fact.step_id].tools
        ):
            reason = "工具事实与模型请求顺序或声明版本不一致"
            raise HarnessError(reason)

    def _review_tool(
        self,
        fact: ToolReviewed,
        review_key: tuple[str, str],
        review: ToolReviewed | None,
    ) -> None:
        """Retain at most one persisted review before this call is settled."""
        if self.tools.get(fact.run_id) is not None or review is not None:
            reason = "工具审查不能并行或对同一调用重复记录"
            raise HarnessError(reason)
        self.reviews[review_key] = fact

    def _start_tool(self, fact: ToolStarted, review: ToolReviewed | None) -> None:
        """Permit tool start only after an optional review allows the action."""
        if self.tools.get(fact.run_id) is not None:
            reason = "同一执行的工具不能并行开始"
            raise HarnessError(reason)
        if review is not None and review.decision != "allow":
            reason = "未通过的工具审查不能启动工具"
            raise HarnessError(reason)
        self.tools[fact.run_id] = fact

    def _finish_tool(
        self,
        fact: ToolFinished,
        review_key: tuple[str, str],
        review: ToolReviewed | None,
        pending: list[CallInfo],
    ) -> None:
        """Settle one result and reject any execution after a denied review."""
        active = self.tools.get(fact.run_id)
        if (
            active is not None
            and (active.step_id, active.call_id, active.tool)
            != (fact.step_id, fact.call_id, fact.tool)
        ) or (fact.started and active is None):
            reason = "工具结果没有对应的执行意图"
            raise HarnessError(reason)
        if (
            review is not None
            and review.decision != "allow"
            and (fact.started or fact.status != "not_executed" or active is not None)
        ):
            reason = "拒绝或失败的工具审查必须保持未执行"
            raise HarnessError(reason)
        self.tools.pop(fact.run_id, None)
        self.reviews.pop(review_key, None)
        pending.pop(0)
        if not pending:
            self.batches.pop(fact.run_id)

    def _delivery(self, event: AIEvent, fact: DeliveryObserved) -> None:
        """Allow late evidence to resolve unknown delivery without repeating sends."""
        requested = self.outbounds.get(fact.outbound_id)
        if (
            requested is None
            or (requested.run_id, requested.step_id, requested.call_id)
            != (fact.run_id, fact.step_id, fact.call_id)
            or any(ref.channel_id != event.channel_id for ref in fact.messages)
        ):
            reason = "平台观察没有对应的投递意图或消息范围错误"
            raise HarnessError(reason)
        previous = self.deliveries.get(fact.outbound_id)
        if previous in {"sent", "failed"} and previous != fact.status:
            reason = "平台观察不能覆盖已经确认的投递结果"
            raise HarnessError(reason)
        self.deliveries[fact.outbound_id] = fact.status
        if fact.status == "sent" and previous != "sent":
            self.last_sent_at_ms = (
                event.created_at_ms
                if self.last_sent_at_ms is None
                else max(self.last_sent_at_ms, event.created_at_ms)
            )
