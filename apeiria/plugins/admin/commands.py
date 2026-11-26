"""Declare native command matchers and handle their input."""

import asyncio
import time
from importlib.metadata import version

import nonebot
from arclet.alconna import Alconna, AllParam, Args, CommandMeta, namespace
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot.permission import SUPERUSER
from nonebot_plugin_alconna import Match, on_alconna
from nonebot_plugin_alconna.uniseg import get_target
from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed

from apeiria.platforms import PlatformIdentity, platform_for_adapter
from apeiria.plugins import address
from apeiria.plugins.commands import NativeInput
from apeiria.restart import Restart, RunError
from apeiria.superusers.claims import ClaimError, Claims

from . import notice
from .config import Config

_restart: Restart | None = None
_claims: Claims | None = None
_restart_lock = asyncio.Lock()

_started = time.monotonic()

with namespace("apeiria.claim") as claim_options:
    claim_options.disable_builtin_options = {"help", "shortcut", "completion"}
    claim = on_alconna(
        Alconna(
            "claim",
            Args["token?", str],
            meta=CommandMeta(description="私聊认领超级用户授权", hide=True),
        ),
        use_cmd_start=True,
        extensions=[NativeInput],
        use_origin=False,
        use_cmd_sep=False,
        auto_send_output=False,
        priority=nonebot.get_plugin_config(Config).admin.priority,
        block=True,
    )

admin = on_alconna(
    Alconna("admin", meta=CommandMeta(description="查看管理命令")),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    permission=SUPERUSER,
    priority=nonebot.get_plugin_config(Config).admin.priority,
    block=True,
)

status = on_alconna(
    Alconna("status", meta=CommandMeta(description="查看实例状态")),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    permission=SUPERUSER,
    priority=nonebot.get_plugin_config(Config).admin.priority,
    block=True,
)

session = on_alconna(
    Alconna("sid", meta=CommandMeta(description="查看当前会话信息")),
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    permission=SUPERUSER,
    priority=nonebot.get_plugin_config(Config).admin.priority,
    block=True,
)

with namespace("apeiria.restart") as restart_options:
    restart_options.disable_builtin_options = {"help", "shortcut", "completion"}
    restart = on_alconna(
        Alconna(
            "restart",
            Args["argument?", AllParam],
            meta=CommandMeta(description="统一重启（不接受参数）"),
        ),
        use_cmd_start=True,
        extensions=[NativeInput],
        use_origin=False,
        use_cmd_sep=False,
        permission=SUPERUSER,
        priority=nonebot.get_plugin_config(Config).admin.priority,
        block=True,
    )


def bind_restart(value: Restart) -> None:
    """Bind the same concrete restart owner used by the managed process entry."""
    global _restart  # noqa: PLW0603 - one native plugin instance per application.
    _restart = value

    async def resume_notice() -> None:
        """Recover a notice only after the application has loaded all plugins."""
        await notice.resume(value)

    nonebot.get_driver().on_startup(resume_notice)


def bind_claims(value: Claims) -> None:
    """Bind the shared claim lifecycle used by CLI, WebUI and this matcher."""
    global _claims  # noqa: PLW0603 - one native plugin instance per application.
    _claims = value


@admin.handle()
async def show_commands() -> None:
    """Show the management command usage to a native superuser."""
    await admin.finish(
        "\n\n".join(
            matcher.command().get_help()
            for matcher in (admin, status, session, restart, claim)
        )
    )


@claim.handle()
async def receive_claim(bot: Bot, event: Event, token: Match[str]) -> None:
    """Consume claim input in private without returning token state to chat."""
    if _claims is None or not token.available:
        return
    try:
        target = get_target(event, bot)
        if not target.private:
            return
        platform = platform_for_adapter(
            bot.adapter.get_name(), getattr(bot, "platform", None)
        )
        identity = PlatformIdentity(platform, event.get_user_id())
        _claims.claim(token.result, identity)
    except (
        ClaimError,
        AttributeError,
        NotImplementedError,
        OSError,
        SerializeFailed,
        ValueError,
    ):
        return


@status.handle()
async def show_status() -> None:
    """Report observable application state without configuration or credentials."""
    adapters = ", ".join(sorted(nonebot.get_adapters())) or "无"
    await status.finish(
        f"Apeiria {version('apeiria_bot')}\n"
        f"运行时间：{int(time.monotonic() - _started)} 秒\n"
        f"已连接 Bot：{len(nonebot.get_bots())}\n"
        f"已加载插件：{len(nonebot.get_loaded_plugins())}\n"
        f"Adapter：{adapters}"
    )


@session.handle()
async def show_session(bot: Bot, event: Event) -> None:
    """Return the native identity used by the current adapter and permissions."""
    identity = event.get_user_id()
    lines = [
        f"Adapter：{bot.type}",
        f"Bot：{bot.self_id}",
        f"用户：{identity}",
        f"会话：{event.get_session_id()}",
        f"事件：{event.get_event_name()}",
    ]
    try:
        target = get_target(event, bot)
    except NotImplementedError, SerializeFailed:
        pass
    else:
        if target.id:
            labels = {"private": "私聊", "group": "群聊", "channel": "频道"}
            lines.append(f"{labels[address.kind(target)]}：{target.id}")
            if target.parent_id:
                lines.append(f"上级场景：{target.parent_id}")
            lines.append(f"规则会话：{address.scene(bot, target)}")
        if identity:
            lines.append(f"规则用户：{address.user(bot, target, identity)}")
    await session.finish("\n".join(lines))


@restart.handle()
async def request_restart(bot: Bot, event: Event, argument: Match[list]) -> None:
    """Request native shutdown after acknowledgment without delivery retries."""
    if argument.available and argument.result:
        await restart.finish("用法：restart（不接受参数）。")
    if _restart is None or not _restart.managed:
        await restart.finish("当前入口不负责进程替换，请通过 apeiria run 启动。")
    async with _restart_lock:
        if _restart.requested:
            await restart.finish("重启已在进行。")
        token = None
        try:
            token = notice.prepare(bot, event)
        except OSError, ValueError:
            logger.exception("Restart notification could not be prepared")
        message = "准备请求统一重启，实际结果请核对实例状态。"
        if token is None:
            message += " 当前会话无法接收重启完成通知。"
        scheduled = False
        try:
            await restart.send(message)
            if token is None:
                _restart.request()
            else:
                _restart.request_notice(token)
            scheduled = True
        except RunError, OSError:
            logger.exception("Administration restart request failed")
            await restart.finish("无法请求重启，请检查应用日志和当前实例状态。")
        finally:
            if token is not None and not scheduled:
                try:
                    notice.discard(token)
                except OSError:
                    logger.exception("Cannot remove unissued restart notification")
