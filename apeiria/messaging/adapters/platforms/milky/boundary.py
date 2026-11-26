"""Decode native Milky messages and send confirmations at the protocol boundary."""

from typing import TYPE_CHECKING, Any

from apeiria.messaging.adapters.base import Confirmation, message_id

if TYPE_CHECKING:
    from nonebot.adapters import Bot as BaseBot
    from nonebot.adapters import Event

    from apeiria.messaging.native.capture import Details


def details(bot: BaseBot, event: Event) -> Details:
    """Project attached Milky group-member facts without a member lookup."""
    from nonebot.adapters.milky import Bot
    from nonebot.adapters.milky.event import MessageEvent

    from apeiria.messaging.native.capture import Details

    if not isinstance(bot, Bot) or not isinstance(event, MessageEvent):
        return Details()
    member = event.data.group_member
    if member is None:
        return Details()
    return Details(
        sender_name=member.card or member.nickname,
        sender_nickname=member.nickname,
        platform_role=member.role,
        sender_title=member.title or None,
    )


def outgoing(api: str, data: dict[str, Any], result: Any) -> tuple[Confirmation, ...]:
    """Scope Milky's confirmed sequence exactly like its incoming SDK identity."""
    from nonebot.adapters.milky import Message
    from nonebot.adapters.milky.model.api import MessageResponse
    from nonebot_plugin_uninfo import Scene, SceneType

    if not isinstance(result, MessageResponse):
        return ()
    private = api == "send_private_message"
    target = message_id(data.get("user_id" if private else "group_id"))
    if target is None:
        reason = "Milky send has no explicit destination"
        raise ValueError(reason)
    message = Message(data["message"])
    replies = message["reply"]
    return (
        Confirmation(
            Scene(target, SceneType.PRIVATE if private else SceneType.GROUP),
            message,
            f"{result.message_seq}@{'friend' if private else 'group'}:{target}",
            sent_at_ms=result.time * 1000,
            reply_to=message_id(replies[0].data.get("message_seq"))
            if replies
            else None,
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
    """Return Milky send confirmations through the shared boundary."""
    del bot, catalog
    if api not in {"send_private_message", "send_group_message"}:
        return None
    return outgoing(api, data, result)


def _provider(bot: BaseBot) -> str:
    """Read Milky's underlying platform, defaulting to its QQ protocol."""
    value = getattr(bot, "platform", None)
    return value if isinstance(value, str) and value else "qq"


def interaction_incoming(bot: BaseBot, event: Event) -> tuple[object, ...]:
    """Translate typed Milky reactions and nudges at the platform boundary."""
    from nonebot.adapters.milky import Bot as NativeBot
    from nonebot.adapters.milky.event import (
        FriendNudgeEvent,
        GroupMessageReactionEvent,
        GroupNudgeEvent,
    )
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.native.session import channel
    from apeiria.messaging.types import NewInteraction

    if not isinstance(bot, NativeBot):
        return ()
    if (
        isinstance(event, GroupMessageReactionEvent)
        and str(event.self_id) == bot.self_id
    ):
        data = event.data
        reaction = (
            "qq:" + data.face_id
            if data.reaction_type == "face"
            else "emoji:" + data.face_id
        )
        return (
            NewInteraction(
                channel=channel(
                    bot,
                    Scene(str(data.group_id), SceneType.GROUP),
                    platform=_provider(bot),
                ),
                kind="reaction",
                actor=str(data.user_id),
                target_external_id=f"{data.message_seq}@group:{data.group_id}",
                reaction=reaction,
                operation="add" if data.is_add else "remove",
                source="event",
                occurred_at_ms=event.time * 1000,
            ),
        )
    if isinstance(event, GroupNudgeEvent) and str(event.self_id) == bot.self_id:
        data = event.data
        if str(data.sender_id) == bot.self_id:
            return ()
        return (
            NewInteraction(
                channel=channel(
                    bot,
                    Scene(str(data.group_id), SceneType.GROUP),
                    platform=_provider(bot),
                ),
                kind="poke",
                actor=str(data.sender_id),
                target_user=str(data.receiver_id),
                source="event",
                occurred_at_ms=event.time * 1000,
            ),
        )
    if (
        isinstance(event, FriendNudgeEvent)
        and str(event.self_id) == bot.self_id
        and event.data.is_self_receive
    ):
        return (
            NewInteraction(
                channel=channel(
                    bot,
                    Scene(str(event.data.user_id), SceneType.PRIVATE),
                    platform=_provider(bot),
                ),
                kind="poke",
                actor=str(event.data.user_id),
                target_user=bot.self_id,
                source="event",
                occurred_at_ms=event.time * 1000,
            ),
        )
    return ()


async def incoming_recall(
    bot: BaseBot, event: Event, messages: object
) -> tuple[object, ...]:
    """Scope Milky sequence identities to confirmed friend or group peers."""
    from nonebot.adapters.milky import Bot as NativeBot
    from nonebot.adapters.milky.event import MessageRecallEvent
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.adapters.recall_support import fact

    del messages
    if (
        not isinstance(bot, NativeBot)
        or not isinstance(event, MessageRecallEvent)
        or str(event.self_id) != bot.self_id
        or event.data.message_scene == "temp"
    ):
        return ()
    data = event.data
    scene = Scene(
        str(data.peer_id),
        SceneType.PRIVATE if data.message_scene == "friend" else SceneType.GROUP,
    )
    return (
        fact(
            bot,
            event,
            scene,
            f"{data.message_seq}@{data.message_scene}:{data.peer_id}",
            operator=str(data.operator_id),
            occurred_at_ms=event.time * 1000,
        ),
    )


async def outgoing_recall(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    messages: object,
) -> tuple[object, ...]:
    """Observe one confirmed Milky private or group deletion."""
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.adapters.base import message_id
    from apeiria.messaging.adapters.recall_support import locate
    from apeiria.messaging.native.observation import snapshot
    from apeiria.messaging.native.session import channel
    from apeiria.messaging.types import NewRecall

    if result not in (None, {}) or api not in {
        "recall_private_message",
        "recall_group_message",
    }:
        return ()
    private = api == "recall_private_message"
    peer = message_id(data.get("user_id" if private else "group_id"))
    sequence = message_id(data.get("message_seq"))
    if peer is None or sequence is None:
        return ()
    scene = Scene(peer, SceneType.PRIVATE if private else SceneType.GROUP)
    observed = snapshot("api", {"api": api, "request": data, "result": result})
    key = channel(bot, scene)
    keys = await locate(
        messages,
        key.platform,
        bot.self_id,
        f"{sequence}@{'friend' if private else 'group'}:{peer}",
    )
    if not keys:
        return ()
    return tuple(
        NewRecall(
            channel=item,
            external_id=f"{sequence}@{'friend' if private else 'group'}:{peer}",
            observation=observed,
        )
        for item in keys
    )
