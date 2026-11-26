"""Handle native messages using ordered standalone reply rules."""

import asyncio
import random
from datetime import datetime

from nonebot import get_plugin_config, on_message
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot.matcher import Matcher
from nonebot_plugin_alconna.uniseg import UniMessage, get_exporter, get_target
from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed

from apeiria.plugins import address

from .config import Config, Reply
from .matching import eligible, render, select
from .rules import DIRECTORY, current, image_path

MAX_IMAGE_SIZE = 16 * 1024 * 1024
replies = on_message(priority=get_plugin_config(Config).replies.priority, block=False)


def _name(value: object, *fields: str) -> str | None:
    """Read already-present display names without requesting platform data."""
    for field in fields:
        item = getattr(value, field, None)
        if isinstance(item, str) and item.strip():
            return item
    return None


def _image(name: str) -> bytes:
    """Read a bounded local image after resolving its current path inside the store."""
    with image_path(DIRECTORY.parent, name).open("rb") as source:
        data = source.read(MAX_IMAGE_SIZE + 1)
    if not data or len(data) > MAX_IMAGE_SIZE:
        reason = "图片为空或超过 16 MiB"
        raise ValueError(reason)
    return data


@replies.handle()
async def respond(bot: Bot, event: Event, matcher: Matcher) -> None:  # noqa: C901
    """Select one matching rule and prepare its complete message before sending."""
    try:
        target = get_target(event, bot)
    except NotImplementedError, SerializeFailed:
        return
    user_id = event.get_user_id()
    if user_id == address.self_id(bot):
        return
    scene = address.kind(target)
    target_id = address.scene(bot, target)
    sender = address.user(bot, target, user_id)
    snapshot = current()
    if snapshot is None:
        return
    text = event.get_plaintext()
    for rule in snapshot:
        if not eligible(rule, scene, target_id, sender):
            continue
        selected = select(rule, text, to_me=event.is_tome())
        if selected is None:
            continue
        trigger, captures = selected
        now = datetime.now().astimezone()
        name = (
            _name(getattr(event, "sender", None), "card", "nickname", "nick", "name")
            or _name(getattr(event, "member", None), "nick", "name")
            or _name(getattr(event, "user", None), "nick", "name")
        )
        context = {
            "platform": address.platform(bot, target),
            "bot_id": bot.self_id,
            "user_id": user_id,
            "user_name": name or user_id,
            "scene_id": target.id,
            "scene": scene,
            "text": text,
            "trigger": trigger,
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M"),
        } | captures
        if target.parent_id:
            context["parent_id"] = target.parent_id
        if scene == "group":
            context["group_id"] = target.id
            group = getattr(event, "group", None)
            context["group_name"] = (
                _name(event, "group_name") or _name(group, "name") or target.id
            )
        elif scene == "channel":
            context["channel_id"] = target.id
        largest = max(item.weight for item in rule.reply)
        weights = [item.weight / largest for item in rule.reply]
        selected_reply = random.choices(rule.reply, weights=weights, k=1)[0]
        if rule.block:
            matcher.stop_propagation()
        await _send(selected_reply, context, rule.source, event, bot)
        return


async def _send(
    reply: Reply, context: dict[str, str], identity: str, event: Event, bot: Bot
) -> None:
    """Prepare and send one reply without retrying uncertain platform effects."""
    try:
        text = render(reply.text, context) if reply.text is not None else None
        raw = await asyncio.to_thread(_image, reply.image) if reply.image else None
        if not text and raw is None:
            reason = "回复展开后为空"
            raise ValueError(reason)  # noqa: TRY301 - preparation shares one failure path.
        message = UniMessage.text(text) if text else UniMessage()
        if raw is not None:
            message.image(raw=raw, name=reply.image or "image.png")
        native = await message.export(bot, fallback=False)
    except Exception:  # noqa: BLE001 - exporters have no common failure type.
        logger.exception("Reply rule {} preparation failed; not sent", identity)
        return
    try:
        await get_exporter(bot).send_to(event, bot, native)
    except Exception:  # noqa: BLE001 - native adapter failures never retry effects.
        logger.exception("Reply rule {} send failed; no retry scheduled", identity)
