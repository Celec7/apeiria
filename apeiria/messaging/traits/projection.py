"""Project supported content traits from durable native message facts."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from pydantic import ValidationError

from apeiria.messaging.traits.types import (
    Content,
    Media,
    Mention,
    Projection,
    ProjectionIssue,
    Reply,
)
from apeiria.platforms.values import PlatformKey

if TYPE_CHECKING:
    from pydantic import JsonValue

    from apeiria.messaging.adapters.content import ContentReader
    from apeiria.messaging.types import MessageContent, Segment

MAX_DEPTH = 8
MAX_PARTS = 4096
_PLAIN = frozenset(
    {
        "text",
        "image",
        "img",
        "photo",
        "record",
        "voice",
        "audio",
        "video",
        "file",
        "document",
        "attachment",
        "reply",
        "quote",
        "reference",
        "face",
        "emoji",
        "custom_emoji",
        "sticker",
        "br",
        "link",
    }
)


def family(platform: str) -> str:
    """Select protocol semantics without dropping the stored platform identity."""
    return PlatformKey.parse(platform).family


def _reader(platform: str) -> ContentReader | None:
    """Resolve optional content readers without importing every platform."""
    from apeiria.messaging.adapters.platforms import content_for

    return content_for(PlatformKey.parse(platform))


def _children(reader: ContentReader | None, part: Segment) -> JsonValue:
    """Locate only protocol-defined nested segment collections."""
    return reader.children(part) if reader is not None and reader.children else None


def _segment(
    raw: Segment | JsonValue, path: tuple[int, ...]
) -> Segment | ProjectionIssue:
    """Preserve invalid nested positions without fabricating a message segment."""
    from apeiria.messaging.types import Segment

    try:
        return raw if isinstance(raw, Segment) else Segment.model_validate(raw)
    except ValidationError:
        return ProjectionIssue(path=path, reason="invalid")


def _walk(
    message: MessageContent, reader: ContentReader | None
) -> Iterator[tuple[tuple[int, ...], Segment] | ProjectionIssue]:
    """Visit native JSON trees within explicit depth and total-part budgets."""
    stack: list[tuple[Iterator[tuple[int, Segment | JsonValue]], tuple[int, ...]]] = [
        (iter(enumerate(message.segments)), ())
    ]
    visited = 0
    while stack:
        iterator, parent = stack[-1]
        try:
            index, raw = next(iterator)
        except StopIteration:
            stack.pop()
            continue
        path = (*parent, index)
        if visited >= MAX_PARTS:
            yield ProjectionIssue(path=path, reason="size")
            return
        visited += 1
        part = _segment(raw, path)
        if isinstance(part, ProjectionIssue):
            yield part
            continue
        yield path, part
        children = _children(reader, part)
        if children is None:
            continue
        if not isinstance(children, list):
            yield ProjectionIssue(path=path, reason="invalid")
        elif len(path) >= MAX_DEPTH:
            yield ProjectionIssue(path=path, reason="depth")
        else:
            stack.append((iter(enumerate(children)), path))


def mentions(message: MessageContent) -> Projection[tuple[Mention, ...]]:
    """Read explicit mentions from native JSON without SDKs, network or mutation.

    Nested quoted and forwarded mentions retain their segment paths. Their
    presence does not imply that the current event addressed or notified a user.
    """
    if getattr(message, "cleared", False):
        return Projection(
            value=(),
            state="partial",
            issues=(ProjectionIssue(path=(), reason="cleared"),),
        )
    reader = _reader(message.channel.platform)
    if reader is None or reader.mention is None:
        return Projection(value=(), state="unsupported")
    values: list[Mention] = []
    issues: list[ProjectionIssue] = []
    for item in _walk(message, reader):
        if isinstance(item, ProjectionIssue):
            issues.append(item)
            continue
        path, part = item
        found = reader.mention(part)
        if found is not None:
            values.extend(value.model_copy(update={"path": path}) for value in found)
        elif part.type not in _PLAIN and not (
            part.type in {"node", "message"}
            and isinstance(_children(reader, part), list)
        ):
            issues.append(ProjectionIssue(path=path, reason="unknown"))
    return Projection(
        value=tuple(values),
        state="partial" if issues else "complete",
        issues=tuple(issues),
    )


def reply(message: MessageContent) -> Projection[Reply | None]:
    """Read a single outer reply while preserving its identifier semantics."""
    if getattr(message, "cleared", False):
        return Projection(
            value=None,
            state="partial",
            issues=(ProjectionIssue(path=(), reason="cleared"),),
        )
    reader = _reader(message.channel.platform)
    if reader is None or reader.reply is None:
        return Projection(value=None, state="unsupported")
    target = message.reply_to
    issues: list[ProjectionIssue] = []
    for index, part in enumerate(message.segments):
        if part.type not in {"reply", "quote", "reference"}:
            continue
        found = reader.reply(part, message.channel)
        if not found.in_scope:
            issues.append(ProjectionIssue(path=(index,), reason="scope"))
        elif found.target is None:
            issues.append(ProjectionIssue(path=(index,), reason="unknown"))
        elif target is not None and found.target != target:
            issues.append(ProjectionIssue(path=(index,), reason="conflict"))
        else:
            target = found.target
    if issues:
        target = None
    value = (
        Reply(target=target, channel=message.channel, namespace=reader.reply_namespace)
        if target
        else None
    )
    return Projection(
        value=value, state="partial" if issues else "complete", issues=tuple(issues)
    )


def media(message: MessageContent) -> Projection[tuple[Media, ...]]:
    """Read protocol-defined media metadata without fetching or decoding bytes."""
    if getattr(message, "cleared", False):
        return Projection(
            value=(),
            state="partial",
            issues=(ProjectionIssue(path=(), reason="cleared"),),
        )
    reader = _reader(message.channel.platform)
    if reader is None or reader.media is None:
        return Projection(value=(), state="unsupported")
    values: list[Media] = []
    issues: list[ProjectionIssue] = []
    for item in _walk(message, reader):
        if isinstance(item, ProjectionIssue):
            issues.append(item)
            continue
        path, part = item
        found = reader.media(part)
        if found is not None:
            values.append(found.model_copy(update={"path": path}))
            if found.id is None and found.url is None:
                issues.append(ProjectionIssue(path=path, reason="unknown"))
        elif part.type in {
            "image",
            "img",
            "photo",
            "audio",
            "voice",
            "record",
            "video",
            "file",
            "document",
            "attachment",
        } or (
            part.type not in _PLAIN
            and not (reader.mention and reader.mention(part) is not None)
            and not (
                part.type in {"node", "message"}
                and isinstance(_children(reader, part), list)
            )
        ):
            issues.append(ProjectionIssue(path=path, reason="unknown"))
    return Projection(
        value=tuple(values),
        state="partial" if issues else "complete",
        issues=tuple(issues),
    )


def project(message: MessageContent) -> Content:
    """Read content traits from one detached message without altering its facts."""
    return Content(
        mentions=mentions(message), reply=reply(message), media=media(message)
    )
