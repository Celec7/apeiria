"""Interpret persisted message segments for attachment ownership and media."""

import re

from pydantic import ValidationError

from apeiria.messaging.attachments.types import MediaSource
from apeiria.messaging.types import (
    AttachmentError,
    AttachmentUnavailableError,
    Message,
    Segment,
)

__all__ = ["attachment_refs", "media_source", "segment_at"]

MAX_PART_DEPTH = 8
REF_PATTERN = re.compile(r"[0-9a-f]{32}")
MEDIA_TYPES = {"image", "record", "audio", "video", "file"}


def attachment_refs(segments: tuple[Segment, ...], depth: int = 0) -> frozenset[str]:
    """Collect image/file refs from one message, including nested node content."""
    if depth > MAX_PART_DEPTH:
        return frozenset()
    found: set[str] = set()
    for part in segments:
        if part.type in {"image", "file"}:
            identity = part.data.get("id")
            if isinstance(identity, str) and REF_PATTERN.fullmatch(identity):
                found.add(identity)
        elif part.type == "node":
            content = part.data.get("content")
            if isinstance(content, list):
                try:
                    nested = tuple(Segment.model_validate(value) for value in content)
                except ValidationError:
                    continue
                found |= attachment_refs(nested, depth + 1)
    return frozenset(found)


def segment_at(parts: tuple[Segment, ...], path: tuple[int, ...]) -> Segment:
    """Locate an attachment inside ordinary segments or nested forward content."""
    if not path or len(path) > MAX_PART_DEPTH or any(index < 0 for index in path):
        reason = "附件消息段位置无效"
        raise AttachmentError(reason)
    try:
        part = parts[path[0]]
        for index in path[1:]:
            content = part.data.get("content") if part.type == "node" else None
            if not isinstance(content, list):
                reason = "附件不在可读取的转发节点中"
                raise AttachmentError(reason)
            part = Segment.model_validate(content[index])
    except (IndexError, ValidationError) as exc:
        reason = "附件消息段不存在或格式无效"
        raise AttachmentError(reason) from exc
    return part


async def media_source(message: Message, path: tuple[int, ...]) -> MediaSource:
    """Resolve one platform media segment into a bounded source value."""
    part = segment_at(message.segments, path)
    if part.type not in MEDIA_TYPES:
        reason = "平台没有提供可下载的附件 URL"
        raise AttachmentError(reason)
    direct = part.data.get("url")
    if isinstance(direct, str) and direct.startswith(("http://", "https://")):
        name = part.data.get("name")
        return MediaSource(
            url=direct,
            name=name if isinstance(name, str) and name else None,
        )
    if message.channel.platform != "onebot.v11":
        reason = "此平台或消息段尚不支持附件获取"
        raise AttachmentError(reason)
    try:
        from apeiria.messaging.adapters.platforms.onebot11.boundary import image_url
    except ImportError as exc:
        reason = "当前未安装 OneBot Adapter，无法解析附件引用"
        raise AttachmentUnavailableError(reason) from exc
    try:
        url = await image_url(message.channel.bot, part)
    except AttachmentError, AttachmentUnavailableError:
        raise
    except Exception as exc:
        reason = "原 OneBot 账号暂时无法解析附件，请检查平台连接"
        raise AttachmentUnavailableError(reason) from exc
    name = part.data.get("name")
    return MediaSource(
        url=url,
        name=name if isinstance(name, str) and name else f"{part.type}-{message.id}",
    )
