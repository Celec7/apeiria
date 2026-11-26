"""Interpret Discord's confirmed messages and explicit channel destinations."""

import asyncio
from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.base import Confirmation, message_id
from apeiria.messaging.native.capture import Details
from apeiria.messaging.types import Identity

if TYPE_CHECKING:
    from nonebot.adapters import Bot as BaseBot
    from nonebot.adapters import Event
    from nonebot.adapters.discord import Bot
    from nonebot.adapters.discord.api import MessageGet
    from nonebot_plugin_uninfo import Scene

LOOKUP_TIMEOUT = 2


def _reply(value: MessageGet) -> str | None:
    """Read only an explicit native reference without fetching the quoted message."""
    from nonebot.adapters.discord.api.types import is_not_unset

    reference = value.message_reference
    return message_id(reference.message_id) if is_not_unset(reference) else None


def details(bot: BaseBot, event: Event) -> Details | None:
    """Preserve physical channel recipients and current message metadata."""
    from nonebot.adapters.discord import Bot
    from nonebot.adapters.discord.api.types import is_not_unset
    from nonebot.adapters.discord.event import (
        DirectMessageCreateEvent,
        GuildMessageCreateEvent,
        MessageCreateEvent,
    )

    if not isinstance(bot, Bot) or not isinstance(event, MessageCreateEvent):
        return None
    private = isinstance(event, DirectMessageCreateEvent)
    own = str(event.author.id) == bot.self_id
    nickname = event.author.global_name or event.author.username
    sender_name = nickname
    platform_role = None
    if isinstance(event, GuildMessageCreateEvent) and is_not_unset(event.member):
        member = event.member
        if is_not_unset(member.nick) and member.nick:
            sender_name = member.nick
        role_ids = tuple(str(role) for role in member.roles)
        permissions = member.permissions if is_not_unset(member.permissions) else None
        if role_ids or permissions is not None:
            platform_role = f"role_ids={','.join(role_ids)}; permissions={permissions}"
    author_bot = is_not_unset(event.author.bot) and event.author.bot is True
    return Details(
        sender_name=sender_name,
        sender_nickname=nickname,
        platform_role=platform_role,
        sender_bot_confirmed=author_bot,
        recipient=Identity(id=bot.self_id, kind="bot")
        if private and not own
        else Identity(id=str(event.channel_id), kind="channel"),
        sent_at_ms=int(event.timestamp.timestamp() * 1000),
        reply_to=_reply(event),
    )


async def _scene(bot: Bot, target: str) -> Scene:
    """Resolve the current DM or guild scene without trusting historical parents."""
    from nonebot.adapters.discord.api import Channel, ChannelType
    from nonebot.adapters.discord.event import (
        DirectMessageCreateEvent,
        GuildMessageCreateEvent,
    )
    from nonebot.matcher import current_bot, current_event
    from nonebot_plugin_uninfo import Scene, SceneType

    event = current_event.get(None) if current_bot.get(None) is bot else None
    if (
        isinstance(event, (DirectMessageCreateEvent, GuildMessageCreateEvent))
        and str(event.channel_id) == target
    ):
        if isinstance(event, DirectMessageCreateEvent):
            return Scene(target, SceneType.PRIVATE)
        return Scene(
            target,
            SceneType.CHANNEL_TEXT,
            parent=Scene(str(event.guild_id), SceneType.GUILD),
        )
    async with asyncio.timeout(LOOKUP_TIMEOUT):
        value = await bot.get_channel(channel_id=int(target))
    if not isinstance(value, Channel) or str(value.id) != target:
        reason = "Discord channel lookup returned a different destination"
        raise ValueError(reason)
    if value.type in {ChannelType.DM, ChannelType.GROUP_DM}:
        return Scene(target, SceneType.PRIVATE)
    parent = message_id(value.guild_id)
    if parent is None:
        reason = "Discord guild channel has no confirmed guild"
        raise ValueError(reason)
    return Scene(target, SceneType.CHANNEL_TEXT, parent=Scene(parent, SceneType.GUILD))


async def outgoing(
    bot: BaseBot, data: dict[str, Any], result: Any
) -> tuple[Confirmation, ...]:
    """Record confirmed response content using the actual channel as recipient."""
    from nonebot.adapters.discord import Bot, Message
    from nonebot.adapters.discord.api import MessageGet

    if not isinstance(bot, Bot) or not isinstance(result, MessageGet):
        return ()
    identity = message_id(result.id)
    if identity is None:
        return ()
    target = str(result.channel_id)
    if (
        message_id(data.get("channel_id")) != target
        or str(result.author.id) != bot.self_id
    ):
        reason = "Discord confirmation does not match the sending bot or destination"
        raise ValueError(reason)
    return (
        Confirmation(
            await _scene(bot, target),
            Message.from_guild_message(result),
            identity,
            sent_at_ms=int(result.timestamp.timestamp() * 1000),
            reply_to=_reply(result),
            recipient=Identity(id=target, kind="channel"),
        ),
    )


async def confirm(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    *,
    catalog: object = None,
) -> tuple[Confirmation, ...] | None:
    """Return Discord send confirmations through the shared boundary."""
    del catalog
    return await outgoing(bot, data, result) if api == "create_message" else None


async def incoming_recall(
    bot: BaseBot, event: Event, messages: object
) -> tuple[object, ...]:
    """Read single and bulk Discord deletes without inventing authors."""
    from nonebot.adapters.discord import Bot as NativeBot
    from nonebot.adapters.discord.event import (
        DirectMessageDeleteBulkEvent,
        DirectMessageDeleteEvent,
        GuildMessageDeleteBulkEvent,
        GuildMessageDeleteEvent,
    )
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.adapters.recall_support import fact

    del messages
    if not isinstance(bot, NativeBot) or not isinstance(
        event,
        (
            DirectMessageDeleteEvent,
            GuildMessageDeleteEvent,
            DirectMessageDeleteBulkEvent,
            GuildMessageDeleteBulkEvent,
        ),
    ):
        return ()
    private = isinstance(
        event, (DirectMessageDeleteEvent, DirectMessageDeleteBulkEvent)
    )
    scene = Scene(
        str(event.channel_id),
        SceneType.PRIVATE if private else SceneType.CHANNEL_TEXT,
        parent=None if private else Scene(str(event.guild_id), SceneType.GUILD),
    )
    targets = (
        event.ids
        if isinstance(
            event, (DirectMessageDeleteBulkEvent, GuildMessageDeleteBulkEvent)
        )
        else (event.id,)
    )
    return tuple(
        fact(bot, event, scene, str(target)) for target in dict.fromkeys(targets)
    )


async def outgoing_recall(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    messages: object,
) -> tuple[object, ...]:
    """Observe one confirmed Discord deletion by physical channel."""
    from apeiria.messaging.adapters.recall_support import locate
    from apeiria.messaging.native.observation import snapshot
    from apeiria.messaging.types import NewRecall

    if result not in (None, {}) or api != "delete_message":
        return ()
    identity = message_id(data.get("message_id"))
    target = message_id(data.get("channel_id"))
    if identity is None or target is None:
        return ()
    keys = await locate(messages, "discord", bot.self_id, identity, target=target)
    if not keys:
        return ()
    observed = snapshot("api", {"api": api, "request": data, "result": result})
    return tuple(
        NewRecall(channel=key, external_id=identity, observation=observed)
        for key in keys
    )
