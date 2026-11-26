"""Define tool settlement values, execution records and durable errors."""

import json
from typing import Literal

from pydantic import Field, JsonValue, model_validator
from pydantic_core import PydanticCustomError

from apeiria.messaging import MessageRef

from .base import Value
from .errors import HarnessError
from .facts import ToolInfo
from .results import Err, Ok, ToolFailure, ToolResult

ToolStatus = Literal["success", "not_executed", "failed", "unknown", "cancelled"]
BusinessOutcome = Literal["ok", "err"]
ExecutionPhase = Literal[
    "not_started", "accepted", "completed", "cancelled", "timeout", "invalid_output"
]
AgentRole = Literal["user", "superuser"]
TaskWaitStatus = Literal["completed", "running"]


def _derived_status(  # noqa: PLR0911 - one explicit projection table.
    business: BusinessOutcome | None, phase: ExecutionPhase, *, unknown: bool
) -> ToolStatus:
    """Project the explicit business and execution axes onto the durable status."""
    if phase == "not_started":
        return "not_executed"
    if phase == "cancelled":
        return "unknown" if unknown else "cancelled"
    if phase == "accepted":
        return "success"
    if phase in {"timeout", "invalid_output"}:
        return "unknown" if unknown else "failed"
    if unknown:
        return "unknown"
    if business == "err":
        return "failed"
    if business == "ok":
        return "success"
    return "failed"


class ToolError(Value):
    """Expose a stable tool failure category without an exception or secret body."""

    code: str
    message: str


class Feedback(Value):
    """Describe platform feedback already produced independently of business success."""

    delivery: Literal["sent", "failed", "unknown"]
    message: MessageRef | None = None
    kind: str = "message"


class DeliveryReceipt(Value):
    """Report the owner's known platform acceptance, not human read or reply."""

    delivery: Literal["sent", "failed", "unknown"]
    messages: tuple[MessageRef, ...] = ()
    code: str | None = None


class InteractionReceipt(Value):
    """Report one platform interaction's known acceptance and identity."""

    delivery: Literal["sent", "failed", "unknown"]
    interaction_id: str | None = None
    message: MessageRef | None = None
    target_user: str | None = None
    code: str | None = None


class ToolOutput(Value):
    """Separate business completion, execution progress and observed effects.

    ``status`` is the serialized projection consumed by durable events. Business
    code selects the business branch and execution phase; status-only
    construction is rejected.
    """

    status: ToolStatus = "success"
    business: BusinessOutcome | None = None
    phase: ExecutionPhase = "completed"
    data: JsonValue = None
    effects: tuple[dict[str, JsonValue], ...] = ()
    feedback: tuple[Feedback, ...] = ()
    limits: tuple[str, ...] = ()
    error: ToolError | None = None
    unknown: bool = False
    task_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")

    @model_validator(mode="before")
    @classmethod
    def _project_status(cls, value: object) -> object:
        """Derive the durable status from the explicit axes."""
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if "status" in data and "business" not in data and "phase" not in data:
            reason = "工具状态必须由业务/执行轴派生，不能直接指定"
            raise ValueError(reason)
        if "status" not in data:
            if "business" not in data and "phase" not in data:
                failed = data.get("error") is not None
                data["business"] = "err" if failed else "ok"
                data["phase"] = "completed"
            business = data.get("business")
            phase = data.get("phase") or "completed"
            data["status"] = _derived_status(
                business, phase, unknown=bool(data.get("unknown", False))
            )
        return data

    @model_validator(mode="after")
    def _consistent_axes(self) -> ToolOutput:
        """Reject a status projection that contradicts the explicit axes."""
        expected = _derived_status(self.business, self.phase, unknown=self.unknown)
        if self.status != expected:
            reason = "工具状态与业务/执行轴不一致"
            raise ValueError(reason)
        return self


def delivery_receipt(output: ToolOutput) -> ToolResult[DeliveryReceipt]:
    """Project one controlled send settlement into its typed business report."""
    messages = tuple(
        item.message for item in output.feedback if item.message is not None
    )
    if output.business == "ok" and not output.unknown:
        return Ok(DeliveryReceipt(delivery="sent", messages=messages))
    code = output.error.code if output.error is not None else "delivery_failed"
    message = output.error.message if output.error is not None else "消息未能投递"
    delivery: Literal["failed", "unknown"] = "unknown" if output.unknown else "failed"
    return Err(
        ToolFailure(
            code=code,
            message=message,
            material=DeliveryReceipt(
                delivery=delivery,
                messages=messages,
                code=code,
            ),
        )
    )


def interaction_receipt(output: ToolOutput) -> ToolResult[InteractionReceipt]:
    """Project one controlled interaction settlement into its typed report."""
    feedback = output.feedback[0] if output.feedback else None
    effect = next(
        (
            item
            for item in output.effects
            if item.get("kind") in {"message.reaction", "message.poke"}
        ),
        None,
    )
    interaction_id = effect.get("interaction_id") if effect is not None else None
    target_user = effect.get("target_user") if effect is not None else None
    receipt = InteractionReceipt(
        delivery=(
            feedback.delivery
            if feedback is not None
            else "unknown"
            if output.unknown
            else "failed"
        ),
        interaction_id=interaction_id if isinstance(interaction_id, str) else None,
        message=feedback.message if feedback is not None else None,
        target_user=target_user if isinstance(target_user, str) else None,
        code=output.error.code if output.error is not None else None,
    )
    if output.business == "ok" and not output.unknown:
        return Ok(receipt)
    code = output.error.code if output.error is not None else "interaction_failed"
    message = output.error.message if output.error is not None else "互动未能完成"
    return Err(ToolFailure(code=code, message=message, material=receipt))


class Invocation(ToolInfo):
    """Freeze one normalized action for persistence, authorization and review."""

    call_id: str
    arguments: str
    required_role: AgentRole = "user"


class ReviewObservation(Value):
    """Point from one tool result to its durable review material."""

    decision: Literal["allow", "deny", "failed"]
    reason: str = Field(default="", max_length=512)
    call_id: str | None = Field(default=None, max_length=64)
    code: str | None = Field(default=None, max_length=64)
    prompt_version: str = Field(default="tool-review-1", max_length=64)
    material_ref: str = Field(pattern=r"^[0-9a-f]{64}$")


class Execution(Value):
    """Retain actual execution and presentation without conflating their failures."""

    invocation: Invocation
    started: bool
    output: ToolOutput
    content: str
    result_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    review: ReviewObservation | None = None
    presentation_failed: bool = False
    elapsed_ms: int = Field(ge=0)


class ToolResultSlice(Value):
    """Return a bounded range from one retained tool result."""

    text: str
    start: int = Field(ge=0)
    next: int | None = Field(default=None, ge=0)
    total: int = Field(ge=0)


class ToolResultMatch(Value):
    """Locate a bounded occurrence in one retained tool result."""

    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str


class ToolResultSearch(Value):
    """Return finite matches and a cursor for continuing through a result."""

    matches: tuple[ToolResultMatch, ...]
    next: int | None = Field(default=None, ge=0)


class BatchResult(Value):
    """Return ordered results, including explicitly unexecuted trailing calls."""

    executions: tuple[Execution, ...]
    ended: bool


class ToolBatchError(HarnessError):
    """Reject a whole response's syntax before any business handler can run."""

    def __init__(self, code: str, message: str, *, call_id: str | None = None) -> None:
        """Keep parser diagnostics separate from raw model arguments."""
        super().__init__(message)
        self.code = code
        self.call_id = call_id


class ReviewDecision(Value):
    """Validate the review model's constrained allow-or-deny response."""

    decision: Literal["allow", "deny"]
    reason: str = Field(max_length=512)


class ReviewReport(Value):
    """Capture one review decision and the exact bounded request used to reach it."""

    decision: Literal["allow", "deny", "failed"]
    reason: str = Field(default="", max_length=512)
    call_id: str | None = Field(default=None, max_length=64)
    code: str | None = Field(default=None, max_length=64)
    prompt_version: str = Field(default="tool-review-1", max_length=64)
    request: dict[str, JsonValue] | None = None
    response: str | None = Field(default=None, max_length=4096)
    elapsed_ms: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def bounded_request(self) -> ReviewReport:
        """Bound retained request material independently from the database limit."""
        if self.request is None:
            return self
        try:
            encoded = json.dumps(
                self.request,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise PydanticCustomError(
                "review_request_json", "Review 请求必须是有限 JSON"
            ) from exc
        if len(encoded) > 32 * 1024:
            raise PydanticCustomError("review_request_size", "Review 请求超过 32 KiB")
        return self


class ReviewError(HarnessError):
    """Report unavailable review without granting execution or exposing model bodies."""

    def __init__(
        self,
        message: str = "自动审查未能完成",
        *,
        code: str = "review_failed",
        call_id: str | None = None,
    ) -> None:
        """Retain a safe failure category and settled model call identity."""
        super().__init__(message)
        self.code = code
        self.call_id = call_id


class ToolRecordError(HarnessError):
    """Stop dependent work when an effect's required fact could not be saved."""

    def __init__(self, call_id: str, output: ToolOutput | None = None) -> None:
        """Preserve a known outcome without claiming reliable execution settlement."""
        super().__init__("工具执行记录未可靠保存，已停止后续处理；请核对实际效果")
        self.call_id = call_id
        self.output = output
