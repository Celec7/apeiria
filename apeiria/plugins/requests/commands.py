"""Parse concise native owner replies and explicit request-prefix commands."""

import nonebot
from arclet.alconna import Alconna, Args, CommandMeta, StrMulti, Subcommand
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot.permission import SUPERUSER
from nonebot.rule import Rule
from nonebot_plugin_alconna import AlcMatches, on_alconna
from nonebot_plugin_alconna.uniseg import UniMessage

from apeiria.messaging.adapters.request_contracts import RequestError

from . import render
from .config import Config
from .input import Input
from .runtime import requests
from .service import boundary, platform_name

ACTIONS = {
    "同意": "approve",
    "approve": "approve",
    "拒绝": "reject",
    "reject": "reject",
    "已同意": "approved",
    "已拒绝": "rejected",
    "未执行": "pending",
    "已失效": "expired",
}
command = on_alconna(
    Alconna(
        "申请",
        Args["after?", str],
        Subcommand("查看", Args["id", str], alias=["show"]),
        Subcommand("同意", Args["id", str]["note", StrMulti, ""], alias=["approve"]),
        Subcommand("拒绝", Args["id", str]["note", StrMulti, ""], alias=["reject"]),
        Subcommand("核对", Args["id", str]["resolution", str], alias=["check"]),
        meta=CommandMeta(description="查看申请，或使用摘要同意、拒绝与核对"),
    ),
    aliases={"requests"},
    permission=SUPERUSER,
    priority=nonebot.get_plugin_config(Config).requests.command_priority,
    block=True,
    use_cmd_start=True,
    use_cmd_sep=False,
    use_origin=False,
    extensions=[Input],
    auto_send_output=False,
    skip_for_unmatch=False,
)


def _action(text: str) -> tuple[str, str] | None:
    """Accept explicit action words and preserve optional reasons as literal text."""
    parts = text.strip().split(maxsplit=1)
    if not parts or (action := ACTIONS.get(parts[0].casefold())) is None:
        return None
    note = parts[1] if len(parts) > 1 else ""
    if action not in {"approve", "reject"} and note:
        return None
    return action, note


async def _replied(bot: Bot, event: Event) -> bool:
    """Match only authorized native quotes linked to a confirmed private notice."""
    if (
        not await SUPERUSER(bot, event)
        or not nonebot.get_plugin_config(Config).requests.enabled
    ):
        return False
    native = boundary(bot)
    if native is None or _action(event.get_plaintext()) is None:
        return False
    identity = native.reply(event)
    if identity is None:
        return False
    return (
        await requests.store.notice_request(
            platform_name(bot), bot.self_id, event.get_user_id(), identity
        )
        is not None
    )


reply = nonebot.on_message(
    Rule(_replied),
    permission=SUPERUSER,
    priority=nonebot.get_plugin_config(Config).requests.command_priority,
    block=True,
)


def _prefix() -> str:
    """Choose a configured command prefix for actionable owner instructions."""
    prefixes = nonebot.get_driver().config.command_start
    return min(prefixes, key=lambda value: (len(value), value)) if prefixes else ""


async def _perform(
    bot: Bot, event: Event, identity: str, action: str, note: str
) -> str | None:
    """Share one source-bound path for quoted actions and explicit commands."""
    value, delivered = await requests.own(
        requests.decide(bot, event, identity, action, note)
    )
    return (
        None
        if delivered
        else render.result(
            value, await requests.store.abbreviate(value.id), prefix=_prefix()
        )
    )


@reply.handle()
async def respond(bot: Bot, event: Event) -> None:
    """Return the outcome unless the current conversation already received it."""
    native = boundary(bot)
    assert native is not None
    try:
        value = await requests.store.notice_request(
            platform_name(bot),
            bot.self_id,
            event.get_user_id(),
            native.reply(event) or "",
        )
        action = _action(event.get_plaintext())
        if value is None or action is None:
            return
        text = await _perform(bot, event, value.id, *action)
    except RequestError as exc:
        text = str(exc)
    except Exception:  # noqa: BLE001 - storage doubt must not invite another approval.
        logger.exception("Request reply outcome unavailable")
        text = "处理结果未确认，请检查存储并核对平台。"
    if text is not None:
        await reply.send(await UniMessage.text(text).export(bot, fallback=False))


@command.handle()
async def manage(bot: Bot, event: Event, result: AlcMatches) -> None:
    """List requests or apply a precisely parsed owner decision."""
    if boundary(bot) is None:
        await command.finish("当前平台未接入申请处理。")
    if not nonebot.get_plugin_config(Config).requests.enabled:
        await command.finish("请求管理已停用。")
    try:
        if not result.matched:
            text = "用法：\n" + command.command().get_help()
        else:
            text = await _manage(bot, event, result)
    except RequestError as exc:
        text = str(exc)
    except Exception:  # noqa: BLE001 - an unconfirmed storage result cannot be replayed.
        logger.exception("Request command outcome unavailable")
        text = "处理结果未确认，请检查存储并核对平台。"
    if text is not None:
        await command.send(UniMessage.text(text))


async def _manage(bot: Bot, event: Event, result: AlcMatches) -> str | None:
    """Translate a matched native command into a list, read or explicit action."""
    if not result.subcommands:
        values = await requests.store.list(platform=platform_name(bot))
        after = result.main_args.get("after")
        if after:
            cursor = await requests.store.get(after, platform=platform_name(bot))
            values = tuple(
                value
                for value in values
                if (value.created_at_ms, value.id) > (cursor.created_at_ms, cursor.id)
            )
        values = tuple(
            value
            for value in values
            if value.state not in {"approved", "rejected", "expired"}
        )
        page = values[:20]
        text = (
            "\n\n".join(
                [
                    render.summary(value, await requests.store.abbreviate(value.id))
                    for value in page
                ]
            )
            if page
            else "暂无待处理或未确认申请。"
        )
        if len(values) > len(page):
            text += f"\n下一页：{_prefix()}申请 " + await requests.store.abbreviate(
                page[-1].id
            )
        if page:
            text += f"\n查看详情：{_prefix()}申请 查看 <摘要>"
    else:
        name, parsed = next(iter(result.subcommands.items()))
        identity = parsed.args["id"]
        value = await requests.store.get(identity, platform=platform_name(bot))
        if name == "查看":
            short = await requests.store.abbreviate(value.id)
            text = (
                render.summary(value, short)
                + "\n"
                + render.result(value, short, prefix=_prefix())
            )
            if value.state in {"pending", "failed"}:
                text += (
                    f"\n{_prefix()}申请 同意 {short} [备注]"
                    f"\n{_prefix()}申请 拒绝 {short} [理由]"
                )
        else:
            action = (
                ACTIONS.get(name)
                if name != "核对"
                else ACTIONS.get(parsed.args["resolution"])
            )
            if action is None or (name == "核对" and action in {"approve", "reject"}):
                reason = "核对结果：已同意 / 已拒绝 / 未执行 / 已失效"
                raise RequestError(reason)
            text = await _perform(
                bot, event, value.id, action, parsed.args.get("note", "")
            )
    return text
