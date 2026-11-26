"""Derive memory subjects, evidence and visibility from Messaging facts."""

from collections.abc import Iterable
from dataclasses import dataclass

from apeiria.db import DbWriteGate
from apeiria.memory.ports import MemoryMessageFacts
from apeiria.messaging import Channel, Message, MessageRef

from .text import excerpt
from .types import (
    MemoryAttribution,
    MemoryAudience,
    MemoryInputError,
    MemoryOperationError,
    MemoryPolicyError,
    MemoryScope,
    MemorySubject,
    MemorySubjectKind,
)

MAX_INPUT_REFS = 32
MAX_EVIDENCE_REFS = 8
MIN_GROUP_MEMBERS = 2


@dataclass(frozen=True, slots=True)
class SourceMessage:
    """Retain one verified source message and its derived evidence excerpt."""

    message: Message
    excerpt: str


@dataclass(frozen=True, slots=True)
class AccessContext:
    """Bind one retrieval or write request to its visible source and subjects."""

    channel: Channel
    now_ms: int
    sources: tuple[SourceMessage, ...]
    speakers: tuple[MemorySubject, ...]
    anchors: tuple[MemorySubject, ...]
    members: tuple[MemorySubject, ...] | None
    membership_degraded: bool


@dataclass(frozen=True, slots=True)
class PreparedWrite:
    """Retain program-derived scope, subject and time anchors for one intent."""

    subject: MemorySubject
    speaker: MemorySubject | None
    attribution: MemoryAttribution
    assertion: str
    scope: MemoryScope
    channel_id: int | None
    audience: MemoryAudience
    evidence: tuple[SourceMessage, ...]
    asserted_at_ms: int
    valid_from_ms: int
    valid_until_ms: int | None
    recorded_at_ms: int


class MemoryAccess:
    """Own source-derived authorization rules shared by memory read and write paths."""

    def __init__(self, gate: DbWriteGate, messages: MemoryMessageFacts) -> None:
        """Bind the storage gate and the Messaging fact owner."""
        self._gate = gate
        self._messages = messages

    async def context(
        self,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...],
        channel_id: int,
        *,
        now_ms: int,
    ) -> AccessContext:
        """Resolve current Run sources and the current membership boundary."""
        channel = await self._messages.get_channel(channel_id)
        if channel is None:
            message = "记忆操作需要已存在的会话"
            raise MemoryInputError(message)
        references = _references(inputs, background)
        if any(reference.channel_id != channel_id for reference in references):
            message = "记忆来源必须属于当前会话"
            raise MemoryInputError(message)
        messages = await self._messages.lookup(
            channel_id, tuple(reference.id for reference in references)
        )
        by_id = {message.id: message for message in messages}
        sources = []
        for reference in references:
            message = by_id.get(reference.id)
            if message is None or message.ref != reference:
                reason = "记忆来源不存在或身份不匹配"
                raise MemoryInputError(reason)
            if message.cleared or message.recalled:
                reason = "记忆来源已被清理或撤回"
                raise MemoryInputError(reason)
            sources.append(
                SourceMessage(
                    message=message,
                    excerpt=excerpt(message.text) if message.text.strip() else "",
                )
            )
        speakers = _unique(
            MemorySubject(
                platform=channel.platform,
                bot=channel.bot,
                id=message.sender,
            )
            for source in sources
            if _human(source.message)
            for message in (source.message,)
        )
        members, degraded = await self._member_subjects(
            channel, speakers, required=channel.kind == "group"
        )
        anchors = list(speakers)
        if channel.kind == "group":
            anchors.append(self.group_subject(channel))
        return AccessContext(
            channel=channel,
            now_ms=now_ms,
            sources=tuple(sources),
            speakers=speakers,
            anchors=_unique(anchors),
            members=members,
            membership_degraded=degraded,
        )

    async def prepare_write(
        self,
        *,
        intent: str,
        attribution: MemoryAttribution,
        assertion: str,
        audience: MemoryAudience,
        subject_kind: MemorySubjectKind,
        evidence_refs: tuple[MessageRef, ...],
        valid_until_ms: int | None,
        context: AccessContext,
    ) -> PreparedWrite:
        """Validate source and visibility policy and derive the stored write plan."""
        evidence = self.evidence(evidence_refs, context)
        for source in evidence:
            if not _human(source.message):
                message = "记忆证据必须是当前人类发言"
                raise MemoryOperationError(message)
        if context.channel.kind == "private" and audience == "conversation":
            message = "私聊不接受会话级可见范围"
            raise MemoryPolicyError(message)
        if audience == "groups" and attribution != "direct":
            message = "跨群个人记忆必须来自本人直接陈述"
            raise MemoryPolicyError(message)
        if subject_kind == "group":
            self._group_evidence(intent, attribution, audience, evidence)
            subject = self.group_subject(context.channel)
            speaker = None
            scope: MemoryScope = "conversation"
            stored_channel = context.channel.id
        else:
            subject = self._person_subject(context.channel, evidence)
            speaker = subject
            if audience == "conversation":
                if context.channel.kind == "private":
                    message = "私聊不接受会话级可见范围"
                    raise MemoryPolicyError(message)
                scope = "conversation"
                stored_channel = context.channel.id
            else:
                scope = "personal"
                stored_channel = None
        if subject_kind == "group" and audience != "conversation":
            message = "群主体只能使用会话级可见范围"
            raise MemoryPolicyError(message)
        if valid_until_ms is not None and valid_until_ms < context.now_ms:
            message = "记忆有效窗口已经结束"
            raise MemoryInputError(message)
        return PreparedWrite(
            subject=subject,
            speaker=speaker,
            attribution=attribution,
            assertion=assertion.strip(),
            scope=scope,
            channel_id=stored_channel,
            audience=audience,
            evidence=evidence,
            asserted_at_ms=context.now_ms,
            valid_from_ms=context.now_ms,
            valid_until_ms=valid_until_ms,
            recorded_at_ms=context.now_ms,
        )

    @staticmethod
    def group_subject(channel: Channel) -> MemorySubject:
        """Project the current channel into its responsible group identity."""
        return MemorySubject(
            platform=channel.platform,
            bot=channel.bot,
            id=channel.target,
            kind="group",
        )

    def evidence(
        self, references: tuple[MessageRef, ...], context: AccessContext
    ) -> tuple[SourceMessage, ...]:
        """Select written evidence only from the exact current Run source set."""
        unique = _unique_references(references)
        if not unique:
            message = "记忆提议需要至少一条证据"
            raise MemoryInputError(message)
        if len(unique) > MAX_EVIDENCE_REFS:
            message = "记忆证据超过上限"
            raise MemoryInputError(message)
        by_id = {source.message.id: source for source in context.sources}
        evidence = []
        for reference in unique:
            source = by_id.get(reference.id)
            if source is None or source.message.ref != reference:
                reason = "记忆证据不在当前 Run 来源中"
                raise MemoryInputError(reason)
            if not source.excerpt:
                reason = "记忆证据消息没有可引用的文本"
                raise MemoryInputError(reason)
            evidence.append(source)
        return tuple(evidence)

    @staticmethod
    def _person_subject(
        channel: Channel, evidence: tuple[SourceMessage, ...]
    ) -> MemorySubject:
        """Require one source speaker and make that person responsible."""
        senders = {source.message.sender for source in evidence}
        if len(senders) != 1:
            message = "个人记忆的证据发言人必须唯一"
            raise MemoryPolicyError(message)
        return MemorySubject(
            platform=channel.platform,
            bot=channel.bot,
            id=next(iter(senders)),
        )

    @staticmethod
    def _group_evidence(
        intent: str,
        attribution: MemoryAttribution,
        audience: MemoryAudience,
        evidence: tuple[SourceMessage, ...],
    ) -> None:
        """Require at least two distinct member statements for a group subject."""
        if intent == "retract":
            message = "群主体记忆不能由个人撤回"
            raise MemoryPolicyError(message)
        if audience != "conversation":
            message = "群主体只能使用会话级可见范围"
            raise MemoryPolicyError(message)
        if attribution != "direct":
            message = "群主体要求成员的直接陈述"
            raise MemoryPolicyError(message)
        senders = {
            source.message.sender for source in evidence if _human(source.message)
        }
        if len(senders) < MIN_GROUP_MEMBERS:
            message = "群主体记忆需要至少两名不同成员的发言"
            raise MemoryPolicyError(message)

    async def _member_subjects(
        self,
        channel: Channel,
        speakers: tuple[MemorySubject, ...],
        *,
        required: bool,
    ) -> tuple[tuple[MemorySubject, ...] | None, bool]:
        """Return current member subjects, failing closed to batch speakers."""
        if not required:
            return None, False
        directory = await self._messages.members(channel)
        if not directory.available or not directory.complete:
            return speakers, True
        return (
            tuple(
                MemorySubject(
                    platform=channel.platform,
                    bot=channel.bot,
                    id=member.id,
                )
                for member in directory.members
            ),
            False,
        )


def _references(
    inputs: tuple[MessageRef, ...], background: tuple[MessageRef, ...]
) -> tuple[MessageRef, ...]:
    """Combine Run sources with stable first-seen order and a bounded size."""
    values = _unique_references((*inputs, *background))
    if len(values) > MAX_INPUT_REFS:
        values = values[:MAX_INPUT_REFS]
    return values


def _unique_references(values: tuple[MessageRef, ...]) -> tuple[MessageRef, ...]:
    """Deduplicate references by message identity while preserving their order."""
    seen: set[int] = set()
    result = []
    for reference in values:
        if reference.id in seen:
            continue
        seen.add(reference.id)
        result.append(reference)
    return tuple(result)


def _unique(values: Iterable[MemorySubject]) -> tuple[MemorySubject, ...]:
    """Deduplicate subjects by durable key while preserving first-seen order."""
    seen: set[str] = set()
    result = []
    for subject in values:
        if subject.key in seen:
            continue
        seen.add(subject.key)
        result.append(subject)
    return tuple(result)


def _human(message: Message) -> bool:
    """Require a verified inbound human message before it can become memory."""
    return (
        message.direction == "in"
        and message.sender_kind == "user"
        and not message.sender_bot_confirmed
        and message.origin.kind in {"human", "unknown"}
    )
