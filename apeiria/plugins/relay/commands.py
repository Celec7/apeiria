"""Declare native command matchers and handle their input."""

import nonebot
from arclet.alconna import Alconna, AllParam, Args, CommandMeta, namespace
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot_plugin_alconna import Match, on_alconna
from nonebot_plugin_alconna.uniseg import (
    Reply,
    Text,
    UniMessage,
    get_target,
)
from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed

from apeiria.messaging.attachments import AttachmentError
from apeiria.plugins import address
from apeiria.plugins.commands import NativeInput
from apeiria.superusers.service import Superusers

from .config import Config
from .delivery import _send, _summary
from .limits import Limit
from .media import _prepare
from .routing import _targets
from .source import describe

MAX_TEXT_LENGTH = 65536

_limit = Limit()
_superusers: Superusers | None = None


def bind_superusers(authority: Superusers) -> None:
    """Bind the application authority used to resolve default recipients."""
    global _superusers  # noqa: PLW0603 - one native plugin per application.
    _superusers = authority


with namespace("apeiria.relay") as relay_options:
    relay_options.disable_builtin_options = {"help", "shortcut", "completion"}
    relay = on_alconna(
        Alconna(
            "传话",
            Args["body?", AllParam],
            meta=CommandMeta(description="向配置的私聊目标留言"),
        ),
        aliases={"feedback"},
        use_cmd_start=True,
        extensions=[NativeInput],
        use_origin=False,
        use_cmd_sep=False,
        priority=nonebot.get_plugin_config(Config).relay.priority,
        block=True,
    )


@relay.handle()
async def forward(bot: Bot, event: Event, body: Match[list]) -> None:
    """Resolve routes and prepare every body before sequential finite sends."""
    if event.get_user_id() == address.self_id(bot):
        return
    try:
        target = get_target(event, bot)
    except NotImplementedError, SerializeFailed:
        await relay.finish("当前 Adapter 不支持传话。")
    content = UniMessage(body.result if body.available else []).exclude(Reply)
    if not content or (
        all(isinstance(part, Text) for part in content)
        and not content.extract_plain_text().strip()
    ):
        await relay.finish("请在命令后写上要留言的内容。")
    options = nonebot.get_plugin_config(Config).relay
    source = describe(bot, event, target)
    header = (options.prefix + "\n\n" if options.prefix else "") + source
    if _superusers is None:
        await relay.finish("超级用户能力尚未组装")
    try:
        recipients = _targets(bot, options, _superusers)
    except ValueError as exc:
        await UniMessage.text(str(exc)).finish()
    if len(header) + len(content.extract_plain_text()) > MAX_TEXT_LENGTH:
        await UniMessage.text(
            "正文加来源说明超过 65536 个字符，未开始目标消息发送"
        ).finish()
    if not _limit.claim((address.platform(bot, target), event.get_user_id()), options):
        await relay.finish("传话太快或当前容量已满，请稍后再试。")
    try:
        messages = await _prepare(bot, recipients, content, header)
    except (ValueError, SerializeFailed, AttachmentError) as exc:
        await UniMessage.text(f"正文准备失败，未开始目标消息发送：{exc}").finish()
    except Exception:  # noqa: BLE001 - exporter upload failures have no common base.
        logger.exception("Relay body preparation failed before target message delivery")
        await UniMessage.text(
            "正文准备未完成，未开始目标消息发送；附件上传可能已发生，请检查日志。"
        ).finish()
    outcomes = [
        await _send(recipient, message)
        for recipient, message in zip(recipients, messages, strict=True)
    ]
    await UniMessage.text(_summary(outcomes)).finish()
