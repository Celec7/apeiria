"""Shared native action helpers and generic Markdown Delta."""

from __future__ import annotations

from typing import Any

from nonebot.exception import ActionFailed

from apeiria.messaging.adapters.base import BasePlatform
from apeiria.messaging.adapters.contracts import (
    OperationContext,
    ResolvedContent,
    SendContext,
    SendResult,
)
from apeiria.messaging.adapters.spec import AdapterSpec, SupportContext
from apeiria.platforms.values import Outcome

__all__ = [
    "MarkdownDelta",
    "_call",
    "_context",
    "_integer",
    "_markdown_parts",
    "_milky_sequence",
    "_passive_event",
]


def _context(ctx: OperationContext) -> SupportContext:
    """Select receipt/event/anchor for a Delta capability check."""
    return ctx.support_context()


def _passive_event(ctx: SendContext) -> bool:
    """Use only a live event whose own identity is the selected reply target."""
    event = ctx.handles.event
    if event is None:
        return False
    if ctx.reply is None:
        return True
    identity = getattr(event, "id", None) or getattr(event, "message_id", None)
    return identity is not None and str(identity) == ctx.reply.external_id


async def _call(bot: Any, api: str, **kwargs: Any) -> Outcome:
    """Call one native API once and classify its effect."""
    try:
        await bot.call_api(api, **kwargs)
    except ActionFailed:
        return "failed"
    except Exception:  # noqa: BLE001 - native effect may already exist.
        return "unknown"
    return "done"


def _integer(value: str) -> int | None:
    """Accept only canonical decimal platform identifiers."""
    return int(value) if value.isascii() and value.isdecimal() else None


def _milky_sequence(value: str) -> int | None:
    """Read a Milky message sequence from its persisted external identity."""
    prefix, separator, _ = value.partition("@group:")
    return _integer(prefix) if separator else None


def _markdown_parts(ctx: SendContext, platform: str, markdown: str) -> list[Any]:
    """Build native Markdown parts after the sender resolved reply targets."""
    from nonebot_plugin_alconna.uniseg import Other, Reply

    from apeiria.messaging.adapters.markdown import markdown_segment

    parts: list[Any] = []
    if ctx.reply is not None:
        parts.append(Reply(ctx.reply.reply_token or ctx.reply.external_id))
    parts.append(Other(markdown_segment(platform, markdown)))
    return parts


class MarkdownDelta(BasePlatform):
    """Send native Markdown while Base owns text and shared actions."""

    def __init__(self, spec: AdapterSpec, platform: str) -> None:
        """Bind one declaration and its native Markdown platform name."""
        super().__init__(spec)
        self.platform = platform

    async def send(self, ctx: SendContext, content: ResolvedContent) -> SendResult:
        """Send Markdown only when the declaration assigns it to this Delta."""
        if content.markdown is None:
            return await super().send(ctx, content)
        markdown = self.spec.content_spec("markdown")
        if (
            markdown is None
            or markdown.implementation(ctx.scene.kind, "target") != "delta"
        ):
            return SendResult(outcome="failed", code="unsupported_content")
        return await self._send_parts(
            ctx,
            _markdown_parts(ctx, self.platform, content.markdown),
        )
