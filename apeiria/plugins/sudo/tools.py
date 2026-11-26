"""Expose reviewed sudo to Harness without making the native command a dependency."""

import nonebot
from nonebot.exception import ActionFailed
from nonebot_plugin_alconna import UniMessage
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from apeiria.access import Context
from apeiria.access.service import Access
from apeiria.harness.api import (
    DeliveryReceipt,
    Err,
    Notice,
    Ok,
    ToolContext,
    ToolFailure,
    ToolObservation,
    ToolResult,
    tool,
)
from apeiria.harness.types import ReviewError
from apeiria.messaging import ChannelKey, Message, MessageError

from .commands import sudo
from .input import split
from .operations import Approval, Result, get_operations
from .resolve import Prepared, prepare

_OWNER = "apeiria.plugins.sudo"
_access: Access | None = None


class Arguments(BaseModel):
    """Select one message and optional execution identity and conversation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    message: str = Field(min_length=1, max_length=8192)
    user: str | None = Field(default=None, min_length=1, max_length=512)
    channel: str | None = Field(default=None, min_length=1, max_length=512)


def bind_access(access: Access) -> None:
    """Bind the application's current plugin response policy."""
    global _access  # noqa: PLW0603 - application-owned plugin binding.
    _access = access


def _binding(prepared: Prepared) -> dict[str, str | int | None]:
    role = prepared.session.member.role if prepared.session.member else None
    return {
        "actor": str(prepared.actor),
        "caller": str(prepared.caller),
        "source_message": prepared.source.id,
        "channel": ChannelKey.model_validate(
            prepared.target_channel.model_dump(exclude={"id", "last_seq"})
        ).model_dump_json(),
        "role": role.id if role is not None else None,
        "message": prepared.message.extract_plain_text(),
    }


async def _prepare(arguments: Arguments, context: ToolContext) -> Prepared:
    context.check()
    references = tuple(
        dict.fromkeys((*context.inputs, *(task.source for task in context.tasks)))
    )
    if (
        not references
        or _access is None
        or nonebot.get_plugin_by_module_name(_OWNER) is None
    ):
        reason = "sudo 缺少可核验的调用授权"
        raise ReviewError(reason, code="sudo_access_denied")
    policy = await _access.snapshot()
    source: Message | None = None
    for reference in references:
        try:
            message = await context.messages.read(reference)
        except MessageError as exc:
            reason = "无法核实 sudo 的请求来源"
            raise ReviewError(reason, code="sudo_access_denied") from exc
        role = context.messages.role_for(message)
        scope = Context(
            platform=context.channel.platform,
            bot=context.channel.bot,
            kind=context.channel.kind,
            parent=context.channel.parent,
            channel=context.channel.target,
            user=message.sender,
        )
        if (
            role is None
            or not policy.decide(_OWNER, scope).allowed
            or (
                role != "superuser"
                and (
                    arguments.user != message.sender
                    or arguments.channel not in {None, context.channel.target}
                )
            )
        ):
            reason = "当前用户无权委托此 sudo 操作"
            raise ReviewError(reason, code="sudo_access_denied")
        source = message
    assert source is not None
    try:
        return await prepare(
            source,
            UniMessage.text(arguments.message),
            user=arguments.user,
            channel=arguments.channel,
        )
    except MessageError as exc:
        raise ReviewError(str(exc), code="sudo_invalid_target") from exc
    except TimeoutError as exc:
        reason = "核实 sudo 请求超时，未执行"
        raise ReviewError(reason, code="sudo_lookup_timeout") from exc
    except (ActionFailed, ValueError, NotImplementedError) as exc:
        reason = "无法核实 sudo 的执行目标"
        raise ReviewError(reason, code="sudo_invalid_target") from exc


def _option(value: str) -> str:
    if (
        any(char.isspace() or char in {'"', "'", "\\"} for char in value)
        or value == "--"
    ):
        reason = "sudo 参数需要明确的会话或用户 ID"
        raise ReviewError(reason, code="sudo_invalid_arguments")
    return value


async def _notice(arguments: Arguments, context: ToolContext) -> Notice:
    prepared = await _prepare(arguments, context)
    prefix = min(
        nonebot.get_driver().config.command_start,
        key=lambda value: (len(value), value),
        default="",
    )
    options = "".join(
        f" {flag} {_option(value)}"
        for flag, value in (("-u", arguments.user), ("-c", arguments.channel))
        if value is not None
    )
    return Notice(
        text=f"{prefix}sudo{options} -- {arguments.message}",
        evidence=_binding(prepared),
    )


async def _execute(arguments: Arguments, context: ToolContext) -> ToolResult[Result]:
    confirmed = context.confirmed_notice
    if confirmed is None or not confirmed.delivery.messages:
        return Err(
            ToolFailure(code="sudo_notice_missing", message="sudo 缺少已确认告知")
        )
    try:
        prepared = await _prepare(arguments, context)
        if confirmed.notice.evidence != _binding(prepared):
            return Err(
                ToolFailure(code="sudo_changed", message="sudo 执行身份或会话已变化")
            )
        result = await get_operations().execute(
            prepared,
            approval=Approval(
                run_id=context.run_id,
                call_id=context.call_id,
                review_ref=confirmed.review_ref,
                notice=confirmed.delivery.messages[0],
            ),
        )
    except (ReviewError, MessageError) as exc:
        return Err(ToolFailure(code="sudo_not_dispatched", message=str(exc)))
    context.observations.effect(
        ToolObservation(
            "sudo.execution",
            {"operation_id": result.operation_id, "status": result.status},
        )
    )
    if result.status == "unknown":
        context.observations.unknown()
        return Err(
            ToolFailure(code="sudo_unknown", message="sudo 结果未确认", material=result)
        )
    if result.status == "no_match":
        return Err(
            ToolFailure(code="sudo_no_match", message="没有匹配的响应", material=result)
        )
    return Ok(result)


@tool(
    "sudo",
    description=(
        "Dispatch one literal native message in the selected conversation. "
        "Use user and channel IDs scoped to the current Bot. By default execute "
        "as the Bot in the current conversation. Bot identity, another user's "
        "identity and a different conversation require a superuser source. "
        "Other users may act as themselves in their own conversation. "
        "A reviewed notice precedes dispatch. Ordinary replies return here."
    ),
    effects="action",
    review=True,
    notice=_notice,
)
async def invoke(arguments: Arguments, context: ToolContext) -> ToolResult[Result]:
    """Execute the reviewed sudo request once."""
    return await _execute(arguments, context)


def _submission(text: str) -> Arguments | None:
    heads = {f"{prefix}sudo" for prefix in nonebot.get_driver().config.command_start}
    words = text.split(maxsplit=1)
    if not words or words[0] not in heads:
        return None
    parts = split(UniMessage.text(text))
    if parts is None:
        reason = "sudo 缺少 -- 消息"
        raise ReviewError(reason, code="sudo_invalid_arguments")
    header, message = parts
    args = sudo.command().parse(header)
    if not args.matched:
        reason = "sudo 参数无效"
        raise ReviewError(reason, code="sudo_invalid_arguments")
    try:
        return Arguments.model_validate(
            {**args.all_matched_args, "message": message.extract_plain_text()}
        )
    except ValidationError as exc:
        reason = "sudo 参数无效或超出长度限制"
        raise ReviewError(reason, code="sudo_invalid_arguments") from exc


async def submission_notice(text: str, context: ToolContext) -> Notice | None:
    """Recognize an Agent's exact plain sudo command before it can be sent."""
    arguments = _submission(text)
    if arguments is None:
        return None
    prepared = await _prepare(arguments, context)
    return Notice(text=text, evidence=_binding(prepared))


async def execute_submission(
    text: str, context: ToolContext
) -> ToolResult[DeliveryReceipt]:
    """Run a sudo submission and report the already confirmed notice delivery."""
    confirmed = context.confirmed_notice
    arguments = _submission(text)
    if confirmed is None or arguments is None:
        return Err(
            ToolFailure(code="sudo_notice_missing", message="sudo 缺少已确认告知")
        )
    result = await _execute(arguments, context)
    if isinstance(result, Err):
        return Err(
            ToolFailure(
                code=result.error.code,
                message=result.error.message,
                material=confirmed.delivery,
            )
        )
    return Ok(confirmed.delivery.model_copy(update={"code": "sudo_dispatch_returned"}))
