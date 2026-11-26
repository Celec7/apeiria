"""Provide the Base platform and protocol-confirmed shared content."""

from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from nonebot.exception import ActionFailed

from apeiria.messaging.adapters.contracts import (
    OperationContext,
    Receipt,
    ResolvedContent,
    RoleView,
    SendContext,
    SendResult,
)
from apeiria.messaging.adapters.spec import AdapterSpec
from apeiria.messaging.types import (
    MemberDirectory,
    MemberProfile,
    OutboundMention,
    OutboundMentionAll,
    OutboundText,
)
from apeiria.platforms.values import (
    ActorRef,
    MessageAnchor,
    Outcome,
)

if TYPE_CHECKING:
    from nonebot.adapters import Message
    from nonebot_plugin_uninfo import Scene

    from apeiria.messaging.types import Identity, Observation

__all__ = ["BasePlatform", "Confirmation", "message_id"]

MAX_BASE_MEMBERS = 512


@dataclass(frozen=True)
class Confirmation:
    """Carry protocol-confirmed content and destination to the shared fact builder."""

    scene: Scene
    message: Message
    external_id: str
    sent_at_ms: int | None = None
    reply_to: str | None = None
    recipient: Identity | None = None
    observation: Observation | None = None


def message_id(value: Any) -> str | None:
    """Accept genuine scalar IDs including zero, excluding booleans and empty IDs."""
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return str(value) or None
    return None


def _target(ctx: OperationContext) -> Any:
    """Build the generic UniSeg destination from a platform-neutral scene."""
    from nonebot_plugin_alconna.uniseg import Target

    source = ctx.receipt.external_id if ctx.receipt is not None else ""
    return Target(
        ctx.scene.id,
        parent_id=ctx.scene.parent,
        channel=ctx.scene.kind == "channel",
        private=ctx.scene.kind == "private",
        source=source,
        self_id=ctx.bot_id,
        adapter=ctx.handles.bot.type,
    )


def _scene_type(kind: str) -> Any:
    """Map a neutral scene kind to Uninfo's scene type."""
    from nonebot_plugin_uninfo import SceneType

    return {
        "private": SceneType.PRIVATE,
        "group": SceneType.GROUP,
        "channel": SceneType.CHANNEL_TEXT,
        "guild": SceneType.GUILD,
    }[kind]


def _member(member: Any) -> MemberProfile:
    """Project one Uninfo member without retaining its native object."""
    roles = tuple(getattr(member, "roles", ()))
    role = roles[0] if roles else getattr(member, "role", None)
    user = member.user
    return MemberProfile(
        id=user.id,
        name=getattr(user, "name", None) or getattr(user, "nick", None),
        card=getattr(member, "nick", None),
        platform_role=getattr(role, "name", None),
    )


class BasePlatform:
    """Implement the platform action seam through Uninfo and UniSeg."""

    def __init__(self, spec: AdapterSpec) -> None:
        """Bind one platform declaration to its Base implementation."""
        self.spec = spec

    async def send(self, ctx: SendContext, content: ResolvedContent) -> SendResult:
        """Send resolved text through UniSeg when Base declares the path."""
        if error := self._content_error(ctx, content):
            return error
        if content.markdown is not None or content.attachments:
            return SendResult(outcome="failed", code="unsupported_content")
        if self.spec.implementation("send", ctx.scene.kind, "target") != "base":
            return SendResult(outcome="failed", code="unsupported_context")
        return await self._send_parts(ctx, self._parts(ctx, content))

    def _content_error(
        self, ctx: SendContext, content: ResolvedContent
    ) -> SendResult | None:
        """Reject content forms this platform does not declare for the scene."""
        if not any(isinstance(part, OutboundMentionAll) for part in content.content):
            return None
        spec = self.spec.content_spec("mention_all")
        if spec is None or spec.implementation(ctx.scene.kind, "target") is None:
            return SendResult(outcome="failed", code="unsupported_content")
        return None

    def _parts(self, ctx: SendContext, content: ResolvedContent) -> list[Any]:
        """Build UniSeg parts while preserving reply and mention intent."""
        from nonebot_plugin_alconna.uniseg import At, AtAll, Reply

        parts: list[Any] = []
        if ctx.reply is not None:
            parts.append(Reply(ctx.reply.reply_token or ctx.reply.external_id))
        for part in content.content:
            if isinstance(part, OutboundText):
                parts.append(part.text)
            elif isinstance(part, OutboundMention):
                parts.append(At("user", part.user.partition(":")[2] or part.user))
            else:
                parts.append(AtAll())
        return parts

    def _result(self, ctx: SendContext, receipt: Any) -> SendResult:
        """Classify one accepted UniSeg result without replaying the send."""
        try:
            reply = receipt.get_reply(0)
        except Exception:  # noqa: BLE001 - accepted output may lack a reply projection.
            reply = None
        values = getattr(receipt, "msg_ids", ())
        native_id = getattr(values[0], "id", None) if values else None
        external_id = native_id or getattr(reply, "id", None)
        if not external_id:
            return SendResult(
                outcome="unknown",
                receipt=None,
                code="message_id_unavailable",
            )
        return SendResult(
            outcome="done",
            receipt=Receipt(
                external_id=str(external_id),
                reply_to=ctx.reply.external_id if ctx.reply is not None else None,
                native_handle=receipt,
            ),
        )

    async def _send_parts(self, ctx: SendContext, parts: list[Any]) -> SendResult:
        """Send prepared UniSeg parts once and classify the external result."""
        from nonebot_plugin_alconna.uniseg import UniMessage

        from apeiria.messaging.origin import origin

        message = UniMessage(parts)
        target = _target(ctx)
        try:
            with origin(ctx.origin):
                receipt = await message.send(target, ctx.handles.bot)
        except ActionFailed:
            return SendResult(outcome="failed", code="platform_rejected")
        except Exception:  # noqa: BLE001 - transport outcome is not inferable.
            return SendResult(outcome="unknown", code="transport_error")
        return self._result(ctx, receipt)

    async def _send_event(self, ctx: SendContext, parts: list[Any]) -> SendResult:
        """Send through a live event so passive reply windows remain usable."""
        from nonebot_plugin_alconna.uniseg import UniMessage

        from apeiria.messaging.origin import origin

        assert ctx.handles.event is not None
        message = UniMessage(parts)
        try:
            with origin(ctx.origin):
                receipt = await message.send(ctx.handles.event, ctx.handles.bot)
        except ActionFailed:
            return SendResult(outcome="failed", code="platform_rejected")
        except Exception:  # noqa: BLE001 - transport outcome is not inferable.
            return SendResult(outcome="unknown", code="transport_error")
        return self._result(ctx, receipt)

    async def recall(  # noqa: C901, PLR0911 - distinct native deletion outcomes.
        self, ctx: OperationContext, target: MessageAnchor
    ) -> Outcome:
        """Delete one message when Base declares the selected context."""
        support_context = ctx.support_context()
        if (
            self.spec.implementation("recall", ctx.scene.kind, support_context)
            != "base"
        ):
            return "failed"
        from nonebot_plugin_alconna.uniseg import get_exporter
        from nonebot_plugin_alconna.uniseg.exporter import MessageExporter

        if ctx.receipt is not None and ctx.receipt.native_handle is not None:
            handle = ctx.receipt.native_handle
            recall = getattr(handle, "recall", None)
            if not callable(recall) or not getattr(handle, "recallable", False):
                return "failed"
            try:
                await recall()
            except NotImplementedError:
                return "failed"
            except Exception:  # noqa: BLE001 - deletion outcome may be unknown.
                return "unknown"
            return "done"
        exporter = get_exporter(ctx.handles.bot)
        if exporter is None or type(exporter).recall is MessageExporter.recall:
            return "failed"
        context = ctx.handles.event or _target(ctx)
        try:
            await exporter.recall(target.external_id, ctx.handles.bot, context)
        except NotImplementedError:
            return "failed"
        except ActionFailed as exc:
            status = getattr(exc, "status_code", None)
            if isinstance(status, int) and status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                return "unknown"
            return "failed"
        except Exception:  # noqa: BLE001 - deletion outcome may be unknown.
            return "unknown"
        return "done"

    async def react(  # noqa: C901, PLR0911 - distinct native reaction outcomes.
        self,
        ctx: OperationContext,
        target: MessageAnchor,
        reaction: Any,
    ) -> Outcome:
        """Apply one reaction when Base declares the selected context."""
        support_context = ctx.support_context()
        if self.spec.implementation("react", ctx.scene.kind, support_context) != "base":
            return "failed"
        from nonebot_plugin_alconna.uniseg import Emoji, get_exporter
        from nonebot_plugin_alconna.uniseg.exporter import MessageExporter

        emoji = Emoji(reaction.value, reaction.value)
        if ctx.receipt is not None and ctx.receipt.native_handle is not None:
            handle = ctx.receipt.native_handle
            reaction_call = getattr(handle, "reaction", None)
            if not callable(reaction_call) or not getattr(
                handle, "reactionable", False
            ):
                return "failed"
            try:
                await reaction_call(emoji, delete=reaction.remove)
            except NotImplementedError:
                return "failed"
            except Exception:  # noqa: BLE001 - reaction outcome may be unknown.
                return "unknown"
            return "done"
        exporter = get_exporter(ctx.handles.bot)
        if exporter is None or type(exporter).reaction is MessageExporter.reaction:
            return "failed"
        context = ctx.handles.event or _target(ctx)
        try:
            await exporter.reaction(
                emoji,
                target.external_id,
                ctx.handles.bot,
                context,
                delete=reaction.remove,
            )
        except NotImplementedError:
            return "failed"
        except ActionFailed as exc:
            status = getattr(exc, "status_code", None)
            if isinstance(status, int) and status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                return "unknown"
            return "failed"
        except Exception:  # noqa: BLE001 - reaction outcome may be unknown.
            return "unknown"
        return "done"

    async def poke(self, ctx: OperationContext, target: ActorRef) -> Outcome:
        """Refuse Base pokes; native Deltas own this action."""
        del ctx, target
        return "failed"

    async def feedback(self, ctx: OperationContext, *, success: bool) -> Outcome:
        """Refuse Base feedback; native Deltas own command reactions."""
        del ctx, success
        return "failed"

    async def query_member(
        self, ctx: OperationContext, user: ActorRef
    ) -> MemberProfile | None:
        """Read one current member through Uninfo."""
        from nonebot_plugin_uninfo import get_interface

        interface = get_interface(ctx.handles.bot)
        if interface is None:
            return None
        try:
            value = await interface.get_member(
                _scene_type(ctx.scene.kind), ctx.scene.id, user.id
            )
        except Exception:  # noqa: BLE001 - unavailable query evidence fails closed.
            return None
        return _member(value) if value is not None else None

    async def query_members(self, ctx: OperationContext) -> MemberDirectory:
        """Enumerate current members with bounded completeness evidence."""
        from nonebot_plugin_uninfo import get_interface

        interface = get_interface(ctx.handles.bot)
        if interface is None:
            return MemberDirectory(available=False, complete=False)
        values: list[MemberProfile] = []
        try:
            async for member in interface.iter_members(
                _scene_type(ctx.scene.kind), ctx.scene.id
            ):
                if len(values) >= MAX_BASE_MEMBERS:
                    return MemberDirectory(
                        available=True,
                        members=tuple(values),
                        complete=False,
                    )
                values.append(_member(member))
        except Exception:  # noqa: BLE001 - a failed query cannot claim completeness.
            return MemberDirectory(available=False, complete=False)
        return MemberDirectory(
            available=bool(values),
            members=tuple(values),
            complete=True,
        )

    async def query_role(
        self, ctx: OperationContext, user: ActorRef
    ) -> RoleView | None:
        """Read one current member's role through Uninfo."""
        from nonebot_plugin_uninfo import get_interface

        interface = get_interface(ctx.handles.bot)
        if interface is None:
            return None
        try:
            member = await interface.get_member(
                _scene_type(ctx.scene.kind), ctx.scene.id, user.id
            )
        except Exception:  # noqa: BLE001 - unavailable role evidence fails closed.
            return None
        if member is None:
            return None
        roles = tuple(getattr(member, "roles", ()))
        role = roles[0] if roles else getattr(member, "role", None)
        if role is None:
            return None
        return RoleView(level=role.level, name=role.name)
