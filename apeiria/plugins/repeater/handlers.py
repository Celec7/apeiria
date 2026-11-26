"""Handle native messages using the configured policy."""

import hashlib
import json

import nonebot
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot_plugin_alconna.uniseg import (
    At,
    AtAll,
    Emoji,
    Text,
    UniMessage,
    get_target,
)
from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed
from nonebot_plugin_alconna.uniseg.segment import Media

from apeiria.plugins import address

from .config import Config
from .rounds import Rounds


def _content(message: UniMessage) -> bytes | None:
    """Compare universal text and stable media identities without reading content."""
    parts = []
    for segment in message:
        if isinstance(segment, Text):
            if segment.styles:
                return None
            parts.append(["text", segment.text])
        elif isinstance(segment, Media):
            if not segment.id:
                return None
            parts.append([segment.type, segment.id])
        elif isinstance(segment, At):
            parts.append([segment.type, segment.flag, segment.target])
        elif isinstance(segment, AtAll):
            parts.append([segment.type, segment.here])
        elif isinstance(segment, Emoji):
            parts.append([segment.type, segment.id])
        else:
            return None
    if not parts or parts == [["text", ""]]:
        return None
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).digest()


_rounds = Rounds()

repeater = nonebot.on_message(
    priority=nonebot.get_plugin_config(Config).repeater.priority, block=False
)


@repeater.handle()
async def repeat(bot: Bot, event: Event) -> None:
    """Repeat the current native message without blocking later message matchers."""
    try:
        target = get_target(event, bot)
    except NotImplementedError, SerializeFailed:
        return
    if target.private:
        return
    user = event.get_user_id()
    if user == address.self_id(bot):
        return
    scope = address.scope(bot, target)
    message = getattr(event, "original_message", None)
    if message is None:
        message = event.get_message()
    try:
        content = _content(UniMessage.of(message, bot=bot))
    except KeyError, TypeError, ValueError, SerializeFailed:
        content = None
    options = nonebot.get_plugin_config(Config).repeater
    if scope in options.blocklist or (
        options.allowlist and scope not in options.allowlist
    ):
        return
    if not _rounds.advance(
        address.key(bot, target),
        content,
        user,
        options,
    ):
        return
    try:
        await bot.send(event, message)
    except Exception:  # noqa: BLE001 - native adapter failures have no shared exception base.
        logger.exception("Group repeat send failed; no automatic retry scheduled")
