"""Send text to a persisted native conversation without depending on Harness."""

import asyncio
import time
from typing import TYPE_CHECKING

from nonebot.log import logger

import apeiria.messaging.sender._delivery as _delivery  # noqa: PLR0402
import apeiria.messaging.sender._mentions as _mentions  # noqa: PLR0402
from apeiria.messaging.adapters.contracts import (
    NativeHandles,
    OperationContext,
    ResolvedAttachment,
    ResolvedContent,
    SendContext,
)
from apeiria.messaging.adapters.platforms import spec_for
from apeiria.messaging.adapters.registry import actions_for_bot, default_registry
from apeiria.messaging.ports import AttachmentStore, MessageService
from apeiria.messaging.types import (
    AttachmentError,
    Channel,
    ChannelKey,
    FormattedMarkdown,
    InteractionDelivery,
    MessageDraft,
    MessageError,
    MessageRef,
    NewInteraction,
    Origin,
    Outbound,
    OutboundAttachment,
    OutboundMention,
    OutboundMentionAll,
    OutboundText,
    PokeRequest,
    ReactionRequest,
)
from apeiria.platforms.values import (
    ActorRef,
    MessageAnchor,
    PlatformKey,
    SceneRef,
)

if TYPE_CHECKING:
    from nonebot.adapters import Bot

POKE_TARGET_COOLDOWN_MS = 30_000


class Sender:
    """Bind one-shot native text delivery to a persisted conversation identity."""

    def __init__(
        self,
        messages: MessageService,
        *,
        allow_mention_all: bool = False,
        attachments: AttachmentStore | None = None,
    ) -> None:
        """Bind the message owner, broadcast policy and optional attachments."""
        self._messages = messages
        self._allow_mention_all = allow_mention_all
        self._attachments = attachments
        self._poke_lock = asyncio.Lock()

    async def __call__(  # noqa: C901, PLR0911, PLR0912, PLR0915 - ordered sender preflights.
        self,
        channel: Channel,
        message: MessageDraft | FormattedMarkdown | str,
        source: Origin,
        reference: MessageRef | None = None,
    ) -> Outbound:
        """Send once and retain accepted status even when history cannot be linked."""
        formatted = message if isinstance(message, FormattedMarkdown) else None
        if isinstance(message, FormattedMarkdown):
            spec = spec_for(PlatformKey.parse(channel.platform))
            markdown = spec.content_spec("markdown")
            if markdown is None or channel.kind not in markdown.scenes:
                return Outbound(status="failed", code="markdown_unavailable")
            draft = MessageDraft(
                content=(OutboundText(type="text", text=message.markdown),),
                reply_to=message.reply_to,
            )
        else:
            draft = (
                MessageDraft(content=(OutboundText(type="text", text=message),))
                if isinstance(message, str)
                else message
            )
        source_message = None
        if reference is not None:
            try:
                source_message = await self._messages.resolve(reference)
            except MessageError:
                return Outbound(status="failed", code="source_unavailable")
            if reference.channel_id != channel.id:
                return Outbound(status="failed", code="source_channel_mismatch")
        reply_message = None
        reply_external_id = None
        reply_message_id = None
        if draft.reply_to is not None:
            try:
                reply_message = await self._messages.resolve(draft.reply_to)
            except MessageError:
                return Outbound(status="failed", code="reply_target_unavailable")
            if reply_message.channel_id != channel.id:
                return Outbound(status="failed", code="reply_target_mismatch")
            if reply_message.external_id is None:
                return Outbound(status="failed", code="reply_identity_unavailable")
            reply_external_id = reply_message.external_id
            reply_message_id = reply_message.id
        bot = _delivery.destination(channel)
        if isinstance(bot, Outbound):
            return bot
        quote_reference = None
        if reply_message_id is not None:
            from apeiria.messaging.adapters.registry import default_registry

            try:
                boundary = default_registry.resolve(bot).observation
            except LookupError, ValueError:
                boundary = None
            if boundary is not None and boundary.supports("reply_token"):
                try:
                    quote_reference = boundary.reply_token(
                        await self._messages.observations(reply_message_id)
                    )
                except MessageError:
                    return Outbound(status="failed", code="reply_reference_unavailable")
                if quote_reference is None:
                    return Outbound(status="failed", code="reply_reference_unavailable")
        mention_ids = {
            part.user: part.user.split(":", 1)[1]
            for part in draft.content
            if isinstance(part, OutboundMention)
            and part.user.partition(":")[0] == channel.platform
        }
        if any(
            isinstance(part, OutboundMention) and part.user not in mention_ids
            for part in draft.content
        ):
            return Outbound(status="failed", code="mention_platform_mismatch")
        if mention_ids:
            resolved = await _mentions.resolve_mentions(
                self._messages, channel, mention_ids
            )
            if resolved is None:
                return Outbound(status="failed", code="mention_target_unavailable")
            mention_ids = resolved
        if any(isinstance(part, OutboundMentionAll) for part in draft.content):
            if not self._allow_mention_all:
                return Outbound(status="failed", code="mention_all_policy_denied")
            if channel.kind != "group":
                return Outbound(status="failed", code="mention_all_group_only")
            code = await _mentions.mention_all_preflight(bot, channel)
            if code is not None:
                return Outbound(status="failed", code=code)
        scene = SceneRef(channel.kind, channel.target, channel.parent)
        reply_anchor = (
            MessageAnchor(
                reply_external_id,
                scene,
                reply_token=quote_reference,
            )
            if reply_external_id is not None
            else None
        )
        source_anchor = (
            MessageAnchor(source_message.external_id, scene)
            if source_message is not None and source_message.external_id is not None
            else None
        )
        if formatted is not None:
            content = ResolvedContent(markdown=formatted.markdown)
        else:
            parts = []
            for part in draft.content:
                if isinstance(part, OutboundText):
                    parts.append(part)
                elif isinstance(part, OutboundMention):
                    parts.append(
                        OutboundMention(
                            type="mention",
                            user=f"{channel.platform}:{mention_ids[part.user]}",
                        )
                    )
                elif not isinstance(part, OutboundAttachment):
                    parts.append(part)
            attachments = await self._resolve_attachments(draft)
            if isinstance(attachments, Outbound):
                return attachments
            content = ResolvedContent(
                content=tuple(parts),
                attachments=attachments,
            )
        ctx = SendContext(
            platform=PlatformKey.parse(channel.platform),
            bot_id=bot.self_id,
            scene=scene,
            handles=NativeHandles(bot=bot),
            reply=reply_anchor,
            source=source_anchor,
            origin=source,
        )
        result = await actions_for_bot(bot).send(ctx, content)
        if result.outcome == "failed":
            return Outbound(status="failed", code=result.code or "platform_rejected")
        if result.outcome == "unknown" or result.receipt is None:
            return Outbound(status="unknown", code=result.code or "transport_error")
        return await _delivery.linked_external(
            self._messages,
            channel,
            result.receipt.external_id,
            source,
            bot.type,
        )

    async def _resolve_attachments(
        self, draft: MessageDraft
    ) -> tuple[ResolvedAttachment, ...] | Outbound:
        """Open every referenced attachment before native dispatch."""
        parts = tuple(
            part for part in draft.content if isinstance(part, OutboundAttachment)
        )
        if not parts:
            return ()
        if self._attachments is None:
            return Outbound(status="failed", code="attachment_unavailable")
        values: list[ResolvedAttachment] = []
        for part in parts:
            try:
                async with self._attachments.open(part.attachment_id) as content:
                    data = content.read()
                    metadata = content.attachment
            except AttachmentError, OSError:
                return Outbound(status="failed", code="attachment_unavailable")
            values.append(
                ResolvedAttachment(
                    attachment_id=metadata.id,
                    name=metadata.name,
                    media_type=metadata.media_type,
                    data=data,
                )
            )
        return tuple(values)

    async def react(  # noqa: PLR0911 - protocol preflight and receipt.
        self, channel: Channel, request: ReactionRequest, source: Origin
    ) -> InteractionDelivery:
        """Send one supported Milky group reaction and retain confirmed evidence."""
        spec = spec_for(PlatformKey.parse(channel.platform))
        reaction = spec.action("react")
        if reaction is None or channel.kind not in reaction.scenes:
            return InteractionDelivery(status="failed", code="unsupported_reaction")
        if source.ref is None:
            return InteractionDelivery(
                status="failed", code="source_identity_unavailable"
            )
        try:
            target = await self._messages.resolve(request.reference)
        except MessageError:
            return InteractionDelivery(
                status="failed", code="reaction_target_unavailable"
            )
        if request.reference.channel_id != channel.id or target.external_id is None:
            return InteractionDelivery(status="failed", code="reaction_target_mismatch")
        bot = _delivery.destination(channel)
        if isinstance(bot, Outbound):
            return InteractionDelivery(status="failed", code=bot.code)
        platform = default_registry.resolve(bot)
        interactions = platform.interactions
        if interactions is None or not interactions.supports("prepare_reaction"):
            return InteractionDelivery(status="failed", code="unsupported_reaction")
        plan = interactions.prepare_reaction(channel, target, request)
        if plan is None:
            return InteractionDelivery(
                status="failed", code="reaction_identity_unavailable"
            )
        ctx = OperationContext(
            platform=PlatformKey.parse(channel.platform),
            bot_id=bot.self_id,
            scene=plan.anchor.scene,
            handles=NativeHandles(bot=bot),
        )
        outcome = await platform.actions.react(ctx, plan.anchor, plan.reaction)
        if outcome != "done":
            return InteractionDelivery(
                status=outcome,
                code="platform_rejected"
                if outcome == "failed"
                else "platform_result_unknown",
            )
        try:
            fact = await self._messages.record_interaction(
                NewInteraction(
                    channel=ChannelKey(
                        platform=channel.platform,
                        bot=channel.bot,
                        kind=channel.kind,
                        target=channel.target,
                        parent=channel.parent,
                    ),
                    kind="reaction",
                    actor=bot.self_id,
                    target_message=request.reference,
                    target_external_id=target.external_id,
                    reaction=request.reaction,
                    operation="remove" if request.remove else "add",
                    source="action",
                    source_identity=source.ref,
                )
            )
        except Exception as exc:  # noqa: BLE001 - accepted action lacks durable fact.
            logger.error(
                "Milky reaction was accepted but Messaging could not persist it "
                "for {}: {}",
                request.reference.id,
                type(exc).__name__,
            )
            return InteractionDelivery(
                status="unknown", code="interaction_fact_unavailable"
            )
        return InteractionDelivery(status="accepted", interaction=fact)

    async def poke(
        self, channel: Channel, request: PokeRequest, source: Origin
    ) -> InteractionDelivery:
        """Poke one current-conversation user with target cooldown."""
        if source.ref is None:
            return InteractionDelivery(
                status="failed", code="source_identity_unavailable"
            )
        target = self._poke_target(channel, request.target_user)
        if isinstance(target, InteractionDelivery):
            return target
        target_user = target
        bot = _delivery.destination(channel)
        if isinstance(bot, Outbound):
            return InteractionDelivery(status="failed", code=bot.code)
        if target_user == bot.self_id:
            return InteractionDelivery(status="failed", code="poke_target_unavailable")
        async with self._poke_lock:
            return await self._poke_locked(channel, bot, target_user, source.ref)

    async def _poke_locked(
        self, channel: Channel, bot: Bot, target_user: str, source_identity: str
    ) -> InteractionDelivery:
        """Serialize cooldown, native delivery and fact persistence per sender."""
        try:
            latest = await self._messages.latest_poke(
                channel.id, actor=bot.self_id, target_user=target_user
            )
        except Exception as exc:  # noqa: BLE001 - fail closed before native action.
            logger.warning(
                "Poke cooldown lookup failed for target {}: {}",
                target_user,
                type(exc).__name__,
            )
            return InteractionDelivery(status="failed", code="cooldown_unavailable")
        if latest is not None:
            happened_at = (
                latest.occurred_at_ms
                if latest.occurred_at_ms is not None
                else latest.created_at_ms
            )
            if time.time_ns() // 1_000_000 - happened_at < POKE_TARGET_COOLDOWN_MS:
                return InteractionDelivery(status="failed", code="target_cooldown")
        members = await self._messages.members(channel, fresh=True)
        if channel.kind == "group":
            available = {member.id for member in members.members}
            if (
                not members.available
                or not members.complete
                or target_user not in available
            ):
                return InteractionDelivery(
                    status="failed", code="poke_target_unavailable"
                )
        elif target_user != channel.target:
            return InteractionDelivery(status="failed", code="poke_target_mismatch")
        scene = SceneRef(channel.kind, channel.target, channel.parent)
        ctx = OperationContext(
            platform=PlatformKey.parse(channel.platform),
            bot_id=bot.self_id,
            scene=scene,
            handles=NativeHandles(bot=bot),
        )
        outcome = await actions_for_bot(bot).poke(ctx, ActorRef(target_user))
        if outcome != "done":
            return InteractionDelivery(
                status=outcome,
                code="platform_rejected"
                if outcome == "failed"
                else "platform_result_unknown",
            )
        return await self._record_poke(channel, bot, target_user, source_identity)

    async def _record_poke(
        self, channel: Channel, bot: Bot, target_user: str, source_identity: str
    ) -> InteractionDelivery:
        """Persist one confirmed native poke as a separate Messaging fact."""
        try:
            fact = await self._messages.record_interaction(
                NewInteraction(
                    channel=ChannelKey(
                        platform=channel.platform,
                        bot=channel.bot,
                        kind=channel.kind,
                        target=channel.target,
                        parent=channel.parent,
                    ),
                    kind="poke",
                    actor=bot.self_id,
                    target_user=target_user,
                    source="action",
                    source_identity=source_identity,
                    occurred_at_ms=time.time_ns() // 1_000_000,
                )
            )
        except Exception as exc:  # noqa: BLE001 - accepted action lacks durable fact.
            logger.error(
                "Poke was accepted but Messaging could not persist it: {}",
                type(exc).__name__,
            )
            return InteractionDelivery(
                status="unknown", code="interaction_fact_unavailable"
            )
        return InteractionDelivery(status="accepted", interaction=fact)

    @staticmethod
    def _poke_target(channel: Channel, reference: str) -> str | InteractionDelivery:
        """Validate a qualified target and supported conversation kind."""
        platform, separator, target_user = reference.partition(":")
        if (
            not separator
            or platform != channel.platform
            or not target_user.isascii()
            or not target_user.isdecimal()
        ):
            return InteractionDelivery(status="failed", code="unsupported_poke")
        if channel.kind not in {"group", "private"}:
            return InteractionDelivery(status="failed", code="unsupported_destination")
        if not channel.target.isascii() or not channel.target.isdecimal():
            return InteractionDelivery(status="failed", code="unsupported_destination")
        return target_user
