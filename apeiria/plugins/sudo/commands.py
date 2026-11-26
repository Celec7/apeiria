"""Admit explicitly authorized human sudo requests from Alconna."""

import asyncio

from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed
from nonebot.permission import SUPERUSER
from nonebot.typing import T_State
from nonebot_plugin_alconna import AlconnaMatches, At, Match, UniMessage, on_alconna
from nonebot_plugin_alconna.uniseg import get_target

from apeiria.messaging import MessageError, get_messages, is_internal_input, message_ref
from apeiria.messaging.native.dispatch import install

from .bridge import install_bridge
from .input import BODY_KEY, OriginalInput, command
from .operations import get_operations
from .resolve import prepare

LOOKUP_TIMEOUT = 10.0

sudo = on_alconna(
    command(),
    use_cmd_start=True,
    use_cmd_sep=False,
    skip_for_unmatch=False,
    auto_send_output=False,
    permission=SUPERUSER,
    rule=lambda: not is_internal_input(),
    extensions=[OriginalInput],
    block=True,
)

install()
install_bridge()


def _identity(argument: Match[At | str], flag: str) -> str | None:
    if not argument.available:
        return None
    value = argument.result
    if isinstance(value, At):
        if value.flag != flag:
            reason = "sudo 参数中的提及类型不匹配"
            raise MessageError(reason)
        return value.target
    return value


@sudo.handle()
async def invoke(
    bot: Bot,
    event: Event,
    state: T_State,
    user: Match[At | str],
    channel: Match[At | str],
    parsed: Arparma = AlconnaMatches(),
) -> None:
    """Resolve the committed caller before submitting the original message once."""
    if (reference := message_ref(state)) is None:
        await sudo.finish("sudo 需要已记录的用户消息")
    body = state.get(BODY_KEY)
    if not parsed.matched or not isinstance(body, UniMessage):
        await sudo.finish("用法：sudo [-u 用户] [-c 会话] -- 消息")
    try:
        async with asyncio.timeout(LOOKUP_TIMEOUT):
            source = await get_messages().resolve(reference)
            prepared = await prepare(
                source,
                body,
                user=_identity(user, "user"),
                channel=_identity(channel, "channel"),
                origin=get_target(event, bot),
            )
            authorized = await SUPERUSER(bot, event)
        if not authorized:
            await sudo.finish("sudo 需要超级用户权限")
        result = await get_operations().execute(prepared)
    except TimeoutError:
        await sudo.finish("核实 sudo 请求超时，未执行")
    except MessageError as exc:
        await sudo.finish(str(exc))
    except ActionFailed, NotImplementedError, ValueError:
        await sudo.finish("无法核实 sudo 的执行目标")
    if result.status == "unknown":
        await sudo.finish("sudo 结果未确认")
    elif result.status == "no_match":
        await sudo.finish("没有匹配的响应")
