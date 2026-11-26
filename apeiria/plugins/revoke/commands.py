"""Declare native command matchers and handle their input."""

import nonebot
from arclet.alconna import Alconna, CommandMeta, namespace
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot.permission import SUPERUSER
from nonebot.rule import Rule
from nonebot_plugin_alconna import on_alconna
from nonebot_plugin_alconna.uniseg import Reply, UniMessage
from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed

from apeiria.messaging.adapters.context import event_context
from apeiria.messaging.adapters.registry import (
    RevokeOps,
    actions_for_bot,
    default_registry,
)
from apeiria.platforms.values import ActorRef

from .actions import remove_message
from .config import Config
from .feedback import feedback
from .input import Input

MIN_ADMIN_ROLE_LEVEL = 9


def _reply_id(bot: Bot, event: Event) -> str | None:
    """Read exactly one portable reply identity without adapter event fields."""
    try:
        message = getattr(event, "original_message", None)
        if message is None:
            message = event.get_message()
        replies = UniMessage.of(message.copy(), bot=bot)[Reply]
    except NotImplementedError, SerializeFailed, KeyError, TypeError, ValueError:
        return None
    return str(replies[0].id) if len(replies) == 1 else None


async def _permitted(bot: Bot, event: Event, permission: str) -> bool:
    """Use SUPERUSER or a resolved current administrator role, failing closed."""
    if permission == "all" or await SUPERUSER(bot, event):
        return True
    try:
        ctx = event_context(bot, event)
    except ValueError, NotImplementedError:
        return False
    if ctx.scene.kind == "private":
        return False
    try:
        role = await actions_for_bot(bot).query_role(ctx, ActorRef(event.get_user_id()))
    except Exception:  # noqa: BLE001 - unavailable authority cannot grant access.
        return False
    return role is not None and role.level >= MIN_ADMIN_ROLE_LEVEL


async def referenced(bot: Bot, event: Event) -> bool:
    """Require a supported reply from another account before command handling."""
    if event.get_type() != "message" or event.get_user_id() == bot.self_id:
        return False
    return _revoke(bot) is not None and _reply_id(bot, event) is not None


def _revoke(bot: Bot) -> RevokeOps | None:
    """Resolve the optional native revoke facet."""
    try:
        return default_registry.resolve(bot).revoke
    except LookupError:
        return None


with namespace("apeiria.revoke") as options:
    options.disable_builtin_options = {"help", "shortcut", "completion"}
    revoke = on_alconna(
        Alconna(
            [""],
            r"re:\s*(?i:撤回|revoke)",
            meta=CommandMeta(description="撤回引用的当前会话机器人消息"),
        ),
        rule=Rule(referenced),
        use_cmd_start=True,
        use_cmd_sep=False,
        use_origin=False,
        extensions=[Input],
        auto_send_output=False,
        priority=nonebot.get_plugin_config(Config).revoke.priority,
        block=False,
    )


@revoke.handle()
async def remove(bot: Bot, event: Event) -> None:
    """Verify scope and permissions before deleting the target and optional trigger."""
    config = nonebot.get_plugin_config(Config).revoke
    if not await _permitted(bot, event, config.permission):
        logger.info(
            "Revoke refused for Bot {} caller {}: native permission",
            bot.self_id,
            event.get_user_id(),
        )
        if config.feedback == "reaction":
            await feedback(bot, event, success=False)
        return
    revoke = _revoke(bot)
    assert revoke is not None
    target_id = await revoke.target(bot, event)
    if target_id is None:
        logger.warning(
            "Revoke reference not verified for Bot {}; no deletion", bot.self_id
        )
        if config.feedback == "reaction":
            await feedback(bot, event, success=False)
        return
    outcome = await remove_message(bot, event, target_id)
    removed_trigger = False
    if outcome == "done":
        logger.info(
            "Revoke target confirmed for Bot {} message {}", bot.self_id, target_id
        )
        if config.remove_trigger:
            trigger_id = revoke.trigger(bot, event)
            if trigger_id is not None:
                await remove_message(bot, event, trigger_id)
                removed_trigger = True
    if config.feedback == "reaction" and outcome != "unknown" and not removed_trigger:
        await feedback(bot, event, success=outcome == "done")
