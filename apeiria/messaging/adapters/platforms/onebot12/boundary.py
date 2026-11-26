"""Decode native OneBot V12 send confirmations at the protocol boundary."""

from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.base import Confirmation, message_id

if TYPE_CHECKING:
    from nonebot.adapters import Bot as BaseBot
    from nonebot.adapters import Event


def outgoing(data: dict[str, Any], result: Any) -> tuple[Confirmation, ...]:
    """Read OneBot V12's explicit scene and confirmed platform ID."""
    from nonebot.adapters.onebot.v12 import Message
    from nonebot_plugin_uninfo import Scene, SceneType

    identity = (
        message_id(result.get("message_id")) if isinstance(result, dict) else None
    )
    if identity is None:
        return ()
    kind = data["detail_type"]
    types = {
        "private": SceneType.PRIVATE,
        "group": SceneType.GROUP,
        "channel": SceneType.CHANNEL_TEXT,
    }
    target = message_id(
        data.get(
            {"private": "user_id", "group": "group_id", "channel": "channel_id"}[kind]
        )
    )
    if target is None:
        reason = "OneBot V12 send has no explicit destination"
        raise ValueError(reason)
    scene = Scene(target, types[kind])
    if kind == "channel":
        parent = message_id(data.get("guild_id"))
        if parent is None:
            reason = "OneBot V12 channel send has no guild ID"
            raise ValueError(reason)
        scene.parent = Scene(parent, SceneType.GUILD)
    message = Message(data["message"])
    reply = message["reply"]
    timestamp = result.get("time")
    return (
        Confirmation(
            scene,
            message,
            identity,
            sent_at_ms=int(timestamp * 1000)
            if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool)
            else None,
            reply_to=message_id(reply[0].data.get("message_id")) if reply else None,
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
    """Return OneBot V12 send confirmations through the shared boundary."""
    del bot, catalog
    return outgoing(data, result) if api == "send_message" else None


async def incoming_recall(
    bot: BaseBot, event: Event, messages: Any
) -> tuple[object, ...]:
    """Preserve OneBot V12 underlying platform and native channel hierarchy."""
    from nonebot.adapters.onebot.v12 import Bot as NativeBot
    from nonebot.adapters.onebot.v12.event import (
        ChannelMessageDeleteEvent,
        GroupMessageDeleteEvent,
        PrivateMessageDeleteEvent,
    )
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.adapters.recall_support import fact, locate
    from apeiria.messaging.native.observation import snapshot
    from apeiria.messaging.types import NewRecall

    if not isinstance(bot, NativeBot) or not isinstance(
        event,
        (PrivateMessageDeleteEvent, GroupMessageDeleteEvent, ChannelMessageDeleteEvent),
    ):
        return ()
    if event.self.user_id != bot.self_id or event.self.platform != bot.platform:
        return ()
    if isinstance(event, PrivateMessageDeleteEvent) and event.user_id == bot.self_id:
        from urllib.parse import quote

        keys = await locate(
            messages,
            "onebot.v12." + quote(event.self.platform, safe=""),
            bot.self_id,
            event.message_id,
        )
        if len(keys) == 1 and keys[0].kind == "private":
            message = await messages.find(  # type: ignore[attr-defined]
                keys[0], direction="out", external_id=event.message_id
            )
            if message is not None and message.sender == bot.self_id:
                return (
                    NewRecall(
                        channel=keys[0],
                        external_id=event.message_id,
                        occurred_at_ms=int(event.time.timestamp() * 1000),
                        observation=snapshot(
                            "event",
                            event.model_dump(mode="python", exclude_unset=True),
                        ),
                    ),
                )
        return ()
    if isinstance(event, ChannelMessageDeleteEvent):
        scene = Scene(
            event.channel_id,
            SceneType.CHANNEL_TEXT,
            parent=Scene(event.guild_id, SceneType.GUILD),
        )
        operator = event.operator_id
    elif isinstance(event, GroupMessageDeleteEvent):
        scene = Scene(event.group_id, SceneType.GROUP)
        operator = event.operator_id
    else:
        scene = Scene(event.user_id, SceneType.PRIVATE)
        operator = None
    return (
        fact(
            bot,
            event,
            scene,
            event.message_id,
            operator=operator,
            occurred_at_ms=int(event.time.timestamp() * 1000),
            platform=bot.platform,
        ),
    )


async def outgoing_recall(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    messages: object,
) -> tuple[object, ...]:
    """Observe one confirmed OneBot V12 deletion."""
    from urllib.parse import quote

    from apeiria.messaging.adapters.recall_support import locate
    from apeiria.messaging.native.observation import snapshot
    from apeiria.messaging.types import NewRecall

    if result not in (None, {}) or api != "delete_message":
        return ()
    identity = message_id(data.get("message_id"))
    native_platform = getattr(bot, "platform", None)
    if identity is None or not isinstance(native_platform, str):
        return ()
    keys = await locate(
        messages,
        "onebot.v12." + quote(native_platform, safe=""),
        bot.self_id,
        identity,
    )
    if len(keys) != 1:
        return ()
    observed = snapshot("api", {"api": api, "request": data, "result": result})
    return tuple(
        NewRecall(channel=key, external_id=identity, observation=observed)
        for key in keys
    )
