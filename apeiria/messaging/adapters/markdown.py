"""Construct native Markdown segments from the declared platform dialect."""

from typing import TYPE_CHECKING

from apeiria.platforms.values import PlatformKey

if TYPE_CHECKING:
    from nonebot.adapters import MessageSegment


def markdown_segment(platform: str, text: str) -> MessageSegment:
    """Wrap unchanged source in the declared platform's native Markdown segment.

    Args:
        platform: Canonical destination platform namespace.
        text: Source already written in that platform's Markdown dialect.

    Returns:
        A native segment for UniSeg's explicit native-segment export boundary.

    Raises:
        ValueError: If no Markdown implementation is declared for the platform.
    """
    from apeiria.messaging.adapters.platforms import spec_for

    spec = spec_for(PlatformKey.parse(platform))
    value = spec.content_spec("markdown")
    match value.dialect if value is not None else None:
        case "discord":
            from nonebot.adapters.discord import MessageSegment

            return MessageSegment.text(text)
        case "feishu_post_md":
            from nonebot.adapters.feishu import MessageSegment

            return MessageSegment.post("", [[{"tag": "md", "text": text}]])
        case "qq_markdown":
            from nonebot.adapters.qq import MessageSegment

            return MessageSegment.markdown(text)
        case _:
            message = "Markdown is unavailable for this platform"
            raise ValueError(message)


__all__ = ["markdown_segment"]
