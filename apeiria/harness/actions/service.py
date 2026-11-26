"""Dispatch reviewed Harness actions and record their external effects."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Literal

from nonebot.log import logger
from pydantic import Field, ValidationError, model_validator

from apeiria.harness.facts.actions import ActionFacts
from apeiria.harness.facts.content import ContentReads
from apeiria.harness.types import (
    Feedback,
    OutboundRequested,
    ReviewObservation,
    Run,
    StepStarted,
    ToolError,
    ToolOutput,
    ToolRecordError,
    Value,
)
from apeiria.messaging import (
    Channel,
    FormattedMarkdown,
    MessageDraft,
    MessageRef,
    Origin,
    OutboundMentionAll,
    OutboundPart,
    OutboundText,
    PokeRequest,
    ReactionRequest,
)
from apeiria.messaging.sender import InteractionDelivery, Outbound
from apeiria.models import GenerationRequest, Text, UserMessage


class SendMessage(Value):
    """Describe bounded message content and explicit current-conversation references."""

    text: str | None = Field(default=None, min_length=1, max_length=65536)
    markdown: str | None = Field(default=None, min_length=1, max_length=65536)
    content: tuple[OutboundPart, ...] | None = Field(
        default=None, min_length=1, max_length=128
    )
    reply_to: MessageRef | None = None

    @model_validator(mode="after")
    def one_content_form(self) -> SendMessage:
        """Require exactly one explicitly selected content representation."""
        if (
            sum(value is not None for value in (self.text, self.markdown, self.content))
            != 1
        ):
            raise ValueError
        return self


Delivery = Outbound
ActionMessage = MessageDraft | FormattedMarkdown | str
Sender = Callable[
    [Channel, ActionMessage, Origin, MessageRef],
    Awaitable[Delivery],
]
Reactor = Callable[[Channel, ReactionRequest, Origin], Awaitable[InteractionDelivery]]
PokeReactor = Callable[[Channel, PokeRequest, Origin], Awaitable[InteractionDelivery]]
RunValidation = Callable[[Run, tuple[MessageRef, ...]], Awaitable[int | None]]


class ExecutionScope(Value):
    """Carry one run's stable source set through nested action callbacks."""

    run: Run
    context_sources: tuple[MessageRef, ...]
    delivery_source: MessageRef


class SendCall(Value):
    """Carry a delivery draft and its exact tool review together."""

    call_id: str
    message: ActionMessage
    review: ReviewObservation | None = None


def _contains_mention_all(message: ActionMessage) -> bool:
    """Recognize structured broadcast intent without inspecting rendered text."""
    return isinstance(message, MessageDraft) and any(
        isinstance(part, OutboundMentionAll) for part in message.content
    )


def _send_message_value(
    arguments: SendMessage,
) -> ActionMessage:
    """Normalize reviewed arguments exactly as the built-in send handler does."""
    if arguments.text is not None and arguments.reply_to is None:
        return arguments.text
    if arguments.markdown is not None:
        return FormattedMarkdown(
            markdown=arguments.markdown, reply_to=arguments.reply_to
        )
    content = (
        (OutboundText(type="text", text=arguments.text),)
        if arguments.text is not None
        else arguments.content
    )
    return MessageDraft(content=content or (), reply_to=arguments.reply_to)


def _not_executed(code: str, message: str) -> ToolOutput:
    """Return a known pre-send rejection without creating an outbound intent."""
    return ToolOutput(phase="not_started", error=ToolError(code=code, message=message))


class ActionDispatcher:
    """Validate and observe one-shot expression actions at their effect boundary."""

    def __init__(
        self,
        actions: ActionFacts,
        content: ContentReads,
        sender: Sender,
        *,
        reactor: Reactor | None = None,
        poker: PokeReactor | None = None,
        allow_mention_all: bool = False,
    ) -> None:
        """Bind durable effect observations and the available Messaging actions."""
        self._actions = actions
        self._content = content
        self._sender = sender
        self._reactor = reactor
        self._poker = poker
        self._allow_mention_all = allow_mention_all

    @property
    def can_react(self) -> bool:
        """Report whether this runtime has a Messaging reaction capability."""
        return self._reactor is not None

    @property
    def can_poke(self) -> bool:
        """Report whether this runtime has a Messaging poke capability."""
        return self._poker is not None

    async def react(
        self,
        scope: ExecutionScope,
        channel: Channel,
        call_id: str,
        request: ReactionRequest,
        validate: RunValidation,
    ) -> ToolOutput:
        """Validate the current Run before one platform interaction attempt."""
        if self._reactor is None:
            return ToolOutput(
                business="err",
                phase="completed",
                error=ToolError(
                    code="reaction_unavailable", message="当前未提供表情回应能力"
                ),
            )
        await validate(scope.run, scope.context_sources)
        source = Origin(
            kind="ai",
            plugin="apeiria.plugins.ai",
            ref=f"{scope.run.id}:{call_id}",
        )
        try:
            result = await self._reactor(channel, request, source)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - platform effect may have occurred.
            logger.warning(
                "Reaction action {} has an unknown outcome: {}",
                call_id,
                type(exc).__name__,
            )
            result = InteractionDelivery(
                status="unknown", code="platform_result_unknown"
            )
        accepted = result.status == "accepted" and result.interaction is not None
        if result.status == "accepted":
            status: Literal["success", "failed", "unknown"] = (
                "success" if result.interaction is not None else "unknown"
            )
            delivery_status: Literal["sent", "failed", "unknown"] = (
                "sent" if result.interaction is not None else "unknown"
            )
            error_code = result.code or (
                None if result.interaction is not None else "interaction_fact_missing"
            )
        else:
            status = result.status
            delivery_status = result.status
            error_code = result.code or "reaction_" + result.status
        return ToolOutput(
            business=(
                "ok" if status == "success" else "err" if status == "failed" else None
            ),
            phase="completed",
            unknown=status == "unknown",
            effects=(
                (
                    {
                        "kind": "message.reaction",
                        "interaction_id": result.interaction.id,
                        "message": request.reference.model_dump(mode="json"),
                        "reaction": request.reaction,
                        "operation": "remove" if request.remove else "add",
                    },
                )
                if accepted and result.interaction is not None
                else ()
            ),
            feedback=(
                Feedback(
                    delivery=delivery_status,
                    message=request.reference if accepted else None,
                    kind="reaction",
                ),
            ),
            error=None
            if status == "success"
            else ToolError(
                code=error_code or "reaction_unknown",
                message="表情回应结果未知，未重试"
                if status == "unknown"
                else "表情回应未被平台接受",
            ),
        )

    async def poke(
        self,
        scope: ExecutionScope,
        channel: Channel,
        call_id: str,
        request: PokeRequest,
        validate: RunValidation,
    ) -> ToolOutput:
        """Validate the current Run before one platform poke attempt."""
        if self._poker is None:
            return ToolOutput(
                business="err",
                phase="completed",
                error=ToolError(
                    code="poke_unavailable", message="当前未提供戳一戳能力"
                ),
            )
        await validate(scope.run, scope.context_sources)
        source = Origin(
            kind="ai",
            plugin="apeiria.plugins.ai",
            ref=f"{scope.run.id}:{call_id}",
        )
        try:
            result = await self._poker(channel, request, source)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - platform effect may have occurred.
            logger.warning(
                "Poke action {} has an unknown outcome: {}",
                call_id,
                type(exc).__name__,
            )
            result = InteractionDelivery(
                status="unknown", code="platform_result_unknown"
            )
        accepted = result.status == "accepted" and result.interaction is not None
        if result.status == "accepted":
            status: Literal["success", "failed", "unknown"] = (
                "success" if result.interaction is not None else "unknown"
            )
            delivery_status: Literal["sent", "failed", "unknown"] = (
                "sent" if result.interaction is not None else "unknown"
            )
            error_code = result.code or (
                None if result.interaction is not None else "interaction_fact_missing"
            )
        else:
            status = result.status
            delivery_status = result.status
            error_code = result.code or "poke_" + result.status
        return ToolOutput(
            business=(
                "ok" if status == "success" else "err" if status == "failed" else None
            ),
            phase="completed",
            unknown=status == "unknown",
            effects=(
                (
                    {
                        "kind": "message.poke",
                        "interaction_id": result.interaction.id,
                        "target_user": request.target_user,
                    },
                )
                if accepted and result.interaction is not None
                else ()
            ),
            feedback=(Feedback(delivery=delivery_status, kind="poke"),),
            error=None
            if status == "success"
            else ToolError(
                code=error_code or "poke_unknown",
                message="戳一戳结果未知，未重试"
                if status == "unknown"
                else "戳一戳未被平台接受",
            ),
        )

    async def send(
        self,
        scope: ExecutionScope,
        step: StepStarted,
        channel: Channel,
        call: SendCall,
        validate: RunValidation,
    ) -> ToolOutput:
        """Persist outbound intent, dispatch once, and retain its observed result."""
        await validate(scope.run, scope.context_sources)
        if _contains_mention_all(call.message):
            if not self._allow_mention_all:
                return _not_executed("mention_all_disabled", "应用策略未允许全体通知")
            if not await self._reviewed_message_matches(
                scope.run, channel, call.call_id, call.message, call.review
            ):
                return _not_executed(
                    "mention_all_review_mismatch",
                    "全体通知与本次审查的目标或内容不一致",
                )
        try:
            outbound = await self._actions.request_outbound(
                step, call.call_id, call.message
            )
        except Exception as exc:
            raise ToolRecordError(call.call_id) from exc
        origin = Origin(
            kind="ai", plugin="apeiria.plugins.ai", ref=outbound.outbound_id
        )
        try:
            delivery = await self._sender(
                channel, call.message, origin, scope.delivery_source
            )
        except asyncio.CancelledError:
            await self._observe(
                outbound,
                Delivery(status="unknown", code="cancelled"),
                call.call_id,
            )
            raise
        except Exception:  # noqa: BLE001 - platform effect may already have occurred.
            delivery = Delivery(status="unknown", code="platform_error")
        return await self._observe(outbound, delivery, call.call_id)

    async def _reviewed_message_matches(  # noqa: PLR0911 - fail closed on malformed review evidence.
        self,
        run: Run,
        channel: Channel,
        call_id: str,
        message: ActionMessage,
        review: ReviewObservation | None,
    ) -> bool:
        """Bind a broadcast to the reviewed run, call, target and exact body."""
        if review is None or review.decision != "allow":
            return False
        report = await self._content.review(run.id, review.material_ref)
        if report is None or report.decision != "allow" or report.request is None:
            return False
        try:
            request = GenerationRequest.model_validate(report.request)
            if (
                len(request.messages) != 2  # noqa: PLR2004 - one system and one evidence message.
                or not isinstance(request.messages[1], UserMessage)
                or len(request.messages[1].content) != 1
                or not isinstance(request.messages[1].content[0], Text)
            ):
                return False
            value = json.loads(request.messages[1].content[0].text)
            if not isinstance(value, dict):
                return False
            call = value["call"]
            scope = value["scope"]
            if not isinstance(call, dict) or not isinstance(scope, dict):
                return False
            arguments = SendMessage.model_validate(call["arguments"])
            expected = _send_message_value(arguments)
            return (
                value.get("run_id") == run.id
                and value.get("call_id") == call_id
                and scope == channel.model_dump(exclude={"last_seq"})
                and call.get("owner") == "apeiria"
                and call.get("name") == "send_message"
                and call.get("effects") == "action"
                and expected == message
            )
        except AttributeError, KeyError, TypeError, ValueError, ValidationError:
            return False

    async def _observe(
        self, outbound: OutboundRequested, delivery: Delivery, call_id: str
    ) -> ToolOutput:
        """Preserve known platform output even when recording its receipt fails."""
        output = ToolOutput(
            business=(
                "ok"
                if delivery.status == "sent"
                else "err"
                if delivery.status == "failed"
                else None
            ),
            phase="completed",
            unknown=delivery.status == "unknown",
            feedback=tuple(
                Feedback(delivery=delivery.status, message=ref)
                for ref in delivery.messages
            )
            or (Feedback(delivery=delivery.status),),
            error=None
            if delivery.status == "sent"
            else ToolError(
                code=delivery.code or "delivery_" + delivery.status,
                message="平台未确认接收，未重试"
                if delivery.status == "unknown"
                else "消息未能投递",
            ),
        )
        try:
            await self._actions.observe_delivery(
                outbound,
                delivery.status,
                messages=delivery.messages,
                code=delivery.code,
            )
        except Exception as exc:
            raise ToolRecordError(call_id, output) from exc
        return output
