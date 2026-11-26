"""Prepare bounded portable media before target message delivery."""

from dataclasses import replace

from nonebot.adapters import Bot, Message
from nonebot_plugin_alconna.uniseg import (
    Other,
    Text,
    UniMessage,
)
from nonebot_plugin_alconna.uniseg.constraint import SerializeFailed
from nonebot_plugin_alconna.uniseg.segment import Media

from apeiria.messaging.attachments import AttachmentError
from apeiria.messaging.ports import AttachmentStore
from apeiria.plugins import address

from .routing import Recipient

MAX_MEDIA_BYTES = 32 * 1024 * 1024

_attachments: AttachmentStore | None = None


def bind_attachments(value: AttachmentStore) -> None:
    """Bind the application's existing attachment owner for explicit media relay."""
    global _attachments  # noqa: PLW0603 - one native plugin instance per application.
    _attachments = value


async def _media(source: Bot, part: Media, budget: int) -> Media:
    """Prepare one portable media source with bounded local content and no origin."""
    if part.children:
        reason = "跨平台附件包含嵌套消息，未开始目标消息发送"
        raise SerializeFailed(reason)
    if address.platform(source) == "webchat" and part.id:
        if _attachments is None:
            reason = "本地附件存储尚未绑定"
            raise ValueError(reason)
        async with _attachments.open(part.id) as content:
            value = content.attachment
            if value.size > budget:
                reason = "跨平台附件内容合计超过 32 MiB，未开始目标消息发送"
                raise ValueError(reason)
            raw = content.read(value.size + 1)
            if len(raw) != value.size:
                reason = "附件内容已变化，未开始目标消息发送"
                raise AttachmentError(reason)
        return replace(
            part,
            id=None,
            url=None,
            path=None,
            raw=raw,
            mimetype=value.media_type,
            name=value.name,
        )
    if part.url and part.url.startswith(("https://", "http://")):
        return replace(part, id=None, path=None, raw=None)
    if part.raw:
        if len(part.raw_bytes) > budget:
            reason = "跨平台附件内容合计超过 32 MiB，未开始目标消息发送"
            raise ValueError(reason)
        return replace(part, id=None, url=None, path=None)
    reason = "跨平台附件缺少可传递内容，未开始目标消息发送"
    raise ValueError(reason)


async def _portable(source: Bot, body: UniMessage) -> UniMessage:
    """Detach foreign identities and share one bounded content snapshot per relay."""
    result = UniMessage()
    size = 0
    for part in body:
        if isinstance(part, Text):
            result.append(replace(part))
        elif isinstance(part, Media):
            value = await _media(source, part, MAX_MEDIA_BYTES - size)
            if value.raw:
                size += len(value.raw_bytes)
            result.append(value)
        else:
            reason = "跨平台正文包含不支持的消息段，未开始目标消息发送"
            raise SerializeFailed(reason)
    return result


async def _prepare(
    source: Bot, recipients: tuple[Recipient, ...], body: UniMessage, header: str
) -> tuple[Message, ...]:
    """Resolve portable material once and strictly export every destination body."""
    portable = (
        await _portable(source, body)
        if any(recipient.bot is not source for recipient in recipients)
        else UniMessage()
    )
    messages = []
    for recipient in recipients:
        message: UniMessage = UniMessage.text(header)
        if recipient.bot is source:
            message.extend(
                Other(part.origin)
                if part.origin is not None and not isinstance(part, Text)
                else part
                for part in body
            )
        else:
            message.extend(portable)
        messages.append(await message.export(recipient.bot, fallback=False))
    return tuple(messages)
