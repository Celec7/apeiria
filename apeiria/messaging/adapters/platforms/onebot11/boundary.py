"""Translate native OneBot V11 messages at the platform boundary."""

from typing import Any, Literal

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    Message,
    MessageEvent,
    MessageSegment,
)
from nonebot.log import logger

from apeiria.messaging.native import capture
from apeiria.messaging.native.observation import snapshot
from apeiria.messaging.types import ChannelKey, Identity, NewMessage, Segment

SEND_APIS = {
    "send_msg",
    "send_private_msg",
    "send_group_msg",
    "send_private_forward_msg",
    "send_group_forward_msg",
}


def details(bot: BaseBot, event: Event) -> capture.Details | None:
    """Supplement shared extraction with original names, time and reply metadata."""
    if not isinstance(bot, Bot) or not isinstance(event, MessageEvent):
        return None
    if event.message_type not in {"private", "group"}:
        return None
    recipient = Identity(id=bot.self_id, kind="bot")
    if event.message_type == "group":
        if not isinstance(event, GroupMessageEvent):
            return None
        recipient = Identity(id=str(event.group_id), kind="group")
    return capture.Details(
        sender_name=event.sender.card or event.sender.nickname,
        sender_nickname=event.sender.nickname,
        platform_role=event.sender.role if event.message_type == "group" else None,
        sender_title=event.sender.title or None,
        recipient=recipient,
        sent_at_ms=event.time * 1000,
        reply_to=_reply(event.original_message)
        or (str(event.reply.message_id) if event.reply is not None else None),
    )


def outgoing(
    bot: BaseBot, api: str, data: dict[str, Any], result: Any
) -> NewMessage | None:
    """Record only sends whose native API result contains a platform message ID."""
    action = api.removesuffix("_async")
    if not isinstance(bot, Bot) or action not in SEND_APIS:
        return None
    message_id = result.get("message_id") if isinstance(result, dict) else None
    if not isinstance(message_id, (str, int)) or isinstance(message_id, bool):
        logger.warning(
            "OneBot {} {} returned no message ID; delivery is unconfirmed and no sent "
            "message was recorded. Check the platform result before any resend.",
            bot.self_id,
            api,
        )
        return None
    kind = _destination(action, data)
    if kind is None:
        reason = "OneBot 发送目标类型无法识别"
        raise ValueError(reason)
    target = data.get("group_id" if kind == "group" else "user_id")
    if "forward" in action:
        message = Message(data["messages"])
    else:
        value = data["message"]
        message = (
            Message(MessageSegment.text(value))
            if isinstance(value, str) and data.get("auto_escape")
            else Message(value)
        )
    return capture.outgoing(
        channel=_channel(bot, kind, target),
        text=message.extract_plain_text(),
        segments=capture.parts(message),
        sender=Identity(id=bot.self_id, kind="bot"),
        recipient=Identity(id=str(target), kind="group" if kind == "group" else "user"),
        reply_to=_reply(message),
        observation=snapshot("api", {"api": api, "request": data, "result": result}),
        external_id=str(message_id),
    )


async def confirm(
    bot: BaseBot,
    api: str,
    data: dict[str, Any],
    result: Any,
    *,
    catalog: object = None,
) -> tuple[NewMessage, ...] | None:
    """Return one confirmed OneBot fact without reading adapter globals."""
    del catalog
    if api.removesuffix("_async") not in SEND_APIS:
        return None
    value = outgoing(bot, api, data, result)
    return (value,) if value is not None else ()


def _reply(message: Message) -> str | None:
    """Read an explicit platform reply identifier without resolving another message."""
    replies = message["reply"]
    value = replies[0].data.get("id") if replies else None
    return str(value) if value is not None else None


def _destination(api: str, data: dict[str, Any]) -> Literal["private", "group"] | None:
    """Follow the OneBot send API's explicit type and group-before-private default."""
    if api.startswith("send_group_"):
        return "group"
    if api.startswith("send_private_"):
        return "private"
    kind = data.get("message_type")
    if kind is None:
        return "group" if data.get("group_id") is not None else "private"
    return kind if kind in {"private", "group"} else None


def _channel(bot: Bot, kind: str, target: Any) -> ChannelKey:
    """Normalize protocol identities without guessing targets from ambient events."""
    if not isinstance(target, (str, int)) or isinstance(target, bool):
        reason = "OneBot 消息缺少有效目标标识"
        raise TypeError(reason)
    return ChannelKey.model_validate(
        {
            "platform": "onebot.v11",
            "bot": bot.self_id,
            "kind": kind,
            "target": str(target),
        }
    )


async def image_url(account: str, part: Segment) -> str:
    """Resolve an image using its original native Bot without reading local paths."""
    import nonebot
    from nonebot.adapters.onebot.v11 import ActionFailed, ApiNotAvailable, NetworkError

    from apeiria.messaging.attachments import (
        AttachmentError,
        AttachmentUnavailableError,
    )

    bot = nonebot.get_bots().get(account)
    if not isinstance(bot, Bot):
        reason = "原 OneBot 账号未连接，无法解析附件引用"
        raise AttachmentUnavailableError(reason)
    file = part.data.get("file")
    if not isinstance(file, str) or not file:
        reason = "图片消息缺少平台文件标识"
        raise AttachmentError(reason)
    try:
        result = await bot.get_image(file=file)
    except ActionFailed as exc:
        reason = "平台无法解析图片，引用可能已失效"
        raise AttachmentError(reason) from exc
    except (ApiNotAvailable, NetworkError) as exc:
        reason = "原 OneBot 账号暂时无法解析附件，请检查平台连接"
        raise AttachmentUnavailableError(reason) from exc
    for field in ("url", "file"):
        value = result.get(field) if isinstance(result, dict) else None
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return value
    reason = "平台没有返回可下载的图片 URL；不会读取平台提供的本地路径"
    raise AttachmentError(reason)


def interaction_incoming(bot: BaseBot, event: Event) -> tuple[object, ...]:
    """Keep the OneBot poke actor and target in the event's conversation."""
    from nonebot.adapters.onebot.v11 import Bot as NativeBot
    from nonebot.adapters.onebot.v11.event import PokeNotifyEvent
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.native.session import channel
    from apeiria.messaging.types import NewInteraction

    if not isinstance(bot, NativeBot) or not isinstance(event, PokeNotifyEvent):
        return ()
    if str(event.self_id) != bot.self_id:
        return ()
    scene = (
        Scene(str(event.group_id), SceneType.GROUP)
        if event.group_id is not None
        else Scene(str(event.user_id), SceneType.PRIVATE)
    )
    return (
        NewInteraction(
            channel=channel(bot, scene),
            kind="poke",
            actor=str(event.user_id),
            target_user=str(event.target_id),
            source="event",
            occurred_at_ms=event.time * 1000,
        ),
    )


async def incoming_recall(
    bot: BaseBot, event: Event, messages: object
) -> tuple[object, ...]:
    """Read friend/group recall scopes and genuine operator metadata."""
    from nonebot.adapters.onebot.v11 import Bot as NativeBot
    from nonebot.adapters.onebot.v11.event import (
        FriendRecallNoticeEvent,
        GroupRecallNoticeEvent,
    )
    from nonebot_plugin_uninfo import Scene, SceneType

    from apeiria.messaging.adapters.recall_support import fact

    del messages
    if (
        not isinstance(bot, NativeBot)
        or not isinstance(event, (FriendRecallNoticeEvent, GroupRecallNoticeEvent))
        or str(event.self_id) != bot.self_id
    ):
        return ()
    if isinstance(event, GroupRecallNoticeEvent):
        scene = Scene(str(event.group_id), SceneType.GROUP)
        operator = str(event.operator_id)
    else:
        scene = Scene(str(event.user_id), SceneType.PRIVATE)
        operator = None
    return (
        fact(
            bot,
            event,
            scene,
            str(event.message_id),
            operator=operator,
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
    """Observe one confirmed OneBot V11 deletion."""
    from apeiria.messaging.adapters.base import message_id
    from apeiria.messaging.adapters.recall_support import locate
    from apeiria.messaging.types import NewRecall

    if result not in (None, {}) or api != "delete_msg":
        return ()
    identity = message_id(data.get("message_id"))
    if identity is None:
        return ()
    keys = await locate(
        messages,
        "onebot.v11",
        bot.self_id,
        identity,  # type: ignore[arg-type]
    )
    if len(keys) != 1:
        return ()
    observed = snapshot("api", {"api": api, "request": data, "result": result})
    return tuple(
        NewRecall(channel=key, external_id=identity, observation=observed)
        for key in keys
    )
