"""Define detached conversation identities and persisted message values."""

import json
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

MAX_CURSOR = 2**63 - 1
MAX_PAGE_SIZE = 200
MAX_ATTACHMENT_SIZE = 32 * 1024 * 1024
MAX_OBSERVATION_SIZE = 1024 * 1024
MAX_OUTBOUND_TEXT_LENGTH = 65536
type ChannelKind = Literal["private", "group", "guild", "channel"]
type Direction = Literal["in", "out"]
type SenderKind = Literal["user", "bot", "unknown"]
type InteractionKind = Literal["reaction", "poke"]
type InteractionOperation = Literal["add", "remove"]
type InteractionSource = Literal["action", "event"]
type RecallKind = Literal["event", "api"]


class MessageError(ValueError):
    """Reject an invalid message query or unavailable conversation."""


class MessageConflictError(MessageError):
    """Reject reuse of an external identity with different message facts."""


class MessageClearedError(MessageConflictError):
    """Refuse reuse of a retained identity whose content has been removed."""


class AttachmentError(ValueError):
    """Reject invalid, expired, missing or incomplete attachment content."""


class AttachmentUnavailableError(RuntimeError):
    """Report a temporarily unavailable attachment source or download capacity."""


class ChannelKey(BaseModel):
    """Identify a conversation within one platform and bot account."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    platform: str = Field(min_length=1, max_length=64)
    bot: str = Field(min_length=1, max_length=256)
    kind: ChannelKind
    target: str = Field(min_length=1, max_length=512)
    parent: str = Field(default="", max_length=512)


class Channel(ChannelKey):
    """Return a stored conversation identity and its last assigned sequence."""

    id: int
    last_seq: int


class ChannelProfile(BaseModel):
    """Describe mutable presentation metadata for one stored conversation."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    channel_id: int
    display_name: str | None = Field(default=None, max_length=512)
    avatar_url: str | None = Field(default=None, max_length=2048)
    source: str = Field(min_length=1, max_length=64)
    fetched_at_ms: int = Field(ge=0)


class IdentityProfile(BaseModel):
    """Describe current presentation metadata for one platform user."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    platform: str = Field(min_length=1, max_length=64)
    bot: str = Field(min_length=1, max_length=256)
    user: str = Field(min_length=1, max_length=512)
    display_name: str | None = Field(default=None, max_length=512)
    avatar_url: str | None = Field(default=None, max_length=2048)
    source: str = Field(min_length=1, max_length=64)
    fetched_at_ms: int = Field(ge=0)


class Segment(BaseModel):
    """Preserve a platform message part as detached JSON without fetching content."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    type: str = Field(min_length=1, max_length=128)
    data: dict[str, JsonValue]


class Identity(BaseModel):
    """Describe a physical participant or destination within a message platform."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(min_length=1, max_length=512)
    kind: Literal["user", "bot", "group", "guild", "channel", "unknown"]
    name: str | None = Field(default=None, max_length=512)


class Origin(BaseModel):
    """Identify content production independently of the physical sending account."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["human", "plugin", "ai", "system", "unknown"] = "unknown"
    plugin: str | None = Field(default=None, min_length=1, max_length=512)
    ref: str | None = Field(default=None, min_length=1, max_length=512)


class Observation(BaseModel):
    """Preserve a JSON platform observation or explain why its body was omitted."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["event", "api"]
    payload: dict[str, JsonValue] | None = None
    omitted: Literal["size", "encoding"] | None = None

    @field_validator("payload")
    @classmethod
    def bounded(cls, value: dict[str, JsonValue] | None) -> dict[str, JsonValue] | None:
        """Keep raw observation bodies below the explicit storage limit."""
        if (
            value is not None
            and len(
                json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            )
            > MAX_OBSERVATION_SIZE
        ):
            reason = "原始观察超过 1 MiB"
            raise ValueError(reason)
        return value

    @model_validator(mode="after")
    def complete_or_omitted(self) -> Observation:
        """Require either a snapshot body or an explicit omission reason."""
        if (self.payload is None) == (self.omitted is None):
            raise ValueError("原始观察需要正文或缺失原因之一")
        return self


class MemberProfile(BaseModel):
    """Project one verified current-group member without a platform object."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(min_length=1, max_length=512)
    name: str | None = Field(default=None, max_length=512)
    card: str | None = Field(default=None, max_length=512)
    platform_role: str | None = Field(default=None, max_length=512)
    title: str | None = Field(default=None, max_length=512)
    is_bot: bool | None = None
    joined_at_ms: int | None = Field(default=None, ge=0)
    union_openid: str | None = Field(default=None, max_length=512)


class MemberDirectory(BaseModel):
    """Return a bounded member enumeration and its completeness evidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    available: bool
    members: tuple[MemberProfile, ...] = Field(default=(), max_length=512)
    complete: bool


class GroupInfo(BaseModel):
    """Describe optional current group metadata without retaining native objects."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(min_length=1, max_length=512)
    name: str | None = Field(default=None, max_length=512)
    description: str | None = Field(default=None, max_length=4096)
    classification: str | None = Field(default=None, max_length=512)
    tags: tuple[str, ...] = ()
    member_count: int | None = Field(default=None, ge=0)


class GroupBotState(BaseModel):
    """Describe the current Bot's role and message policy inside one group."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    role: str | None = Field(default=None, max_length=512)
    allow_proactive: bool | None = None
    receive_setting: Literal["all", "only_mention", "mention_and_context"] | None = None
    joined_at_ms: int | None = Field(default=None, ge=0)


class MessageRef(BaseModel):
    """Refer to a committed message with its exact conversation and sequence."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: int = Field(strict=True, ge=1, le=MAX_CURSOR)
    channel_id: int = Field(strict=True, ge=1, le=MAX_CURSOR)
    seq: int = Field(strict=True, ge=1, le=MAX_CURSOR)


class InteractionRef(BaseModel):
    """Refer to one persisted interaction in its owning conversation."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: int = Field(strict=True, ge=1, le=MAX_CURSOR)
    channel_id: int = Field(strict=True, ge=1, le=MAX_CURSOR)


class ReactionRequest(BaseModel):
    """Select one supported reaction change on a persisted message."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    reference: MessageRef
    reaction: str = Field(pattern=r"^qq:[0-9]{1,6}$")
    remove: bool = False


class PokeRequest(BaseModel):
    """Select one verified current-conversation user for a native poke."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    target_user: str = Field(min_length=3, max_length=512)


class NewInteraction(BaseModel):
    """Describe a verified platform interaction without creating a message."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    channel: ChannelKey
    kind: Literal["reaction", "poke"]
    actor: str = Field(min_length=1, max_length=512)
    target_user: str | None = Field(default=None, max_length=512)
    target_message: MessageRef | None = None
    target_external_id: str | None = Field(default=None, max_length=512)
    reaction: str | None = Field(default=None, max_length=128)
    operation: Literal["add", "remove"] | None = None
    source: Literal["action", "event"]
    source_identity: str | None = Field(default=None, max_length=512)
    occurred_at_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def valid_shape(self) -> NewInteraction:
        """Require each interaction kind to carry its own target and operation."""
        if self.kind == "reaction":
            if (
                (self.target_message is None and self.target_external_id is None)
                or self.reaction is None
                or self.operation is None
                or self.target_user is not None
            ):
                raise ValueError
        elif (
            self.target_user is None
            or self.target_message is not None
            or self.target_external_id is not None
            or self.reaction is not None
            or self.operation is not None
        ):
            raise ValueError
        return self


class Interaction(BaseModel):
    """Return one detached interaction fact with its own ordered cursor."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: int
    channel_id: int
    kind: Literal["reaction", "poke"]
    actor: str
    target_user: str | None = None
    target_message: MessageRef | None = None
    target_external_id: str | None = None
    reaction: str | None = None
    operation: Literal["add", "remove"] | None = None
    source: Literal["action", "event"]
    source_identity: str | None = None
    occurred_at_ms: int | None = None
    created_at_ms: int

    @property
    def ref(self) -> InteractionRef:
        """Return the stable identity without projecting it as a message."""
        return InteractionRef(id=self.id, channel_id=self.channel_id)


class OutboundText(BaseModel):
    """Describe literal text inside a structured outbound message."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    type: Literal["text"]
    text: str = Field(min_length=1, max_length=MAX_OUTBOUND_TEXT_LENGTH)


class OutboundMention(BaseModel):
    """Identify one current-conversation member by a platform-qualified ID."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    type: Literal["mention"]
    user: str = Field(min_length=3, max_length=576)

    @field_validator("user")
    @classmethod
    def qualified_user(cls, value: str) -> str:
        """Require one nonempty platform namespace and one physical ID."""
        platform, separator, identity = value.partition(":")
        if not platform or not separator or not identity or ":" in identity:
            raise ValueError
        return value


class OutboundMentionAll(BaseModel):
    """Describe an explicit platform broadcast to every group member."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    type: Literal["mention_all"]


class OutboundAttachment(BaseModel):
    """Reference one persisted attachment for a platform-specific send."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    type: Literal["attachment"]
    attachment_id: str = Field(pattern=r"^[0-9a-f]{32}$")


type OutboundPart = Annotated[
    OutboundText | OutboundMention | OutboundMentionAll | OutboundAttachment,
    Field(discriminator="type"),
]


class MessageDraft(BaseModel):
    """Carry bounded text, mentions, attachments and an optional reply target."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    content: tuple[OutboundPart, ...] = Field(default=(), max_length=128)
    reply_to: MessageRef | None = None

    @model_validator(mode="after")
    def bounded_text(self) -> MessageDraft:
        """Bound literal text and reject repeated or empty content."""
        text_length = sum(
            len(part.text) for part in self.content if isinstance(part, OutboundText)
        )
        if (
            not self.content
            or text_length > MAX_OUTBOUND_TEXT_LENGTH
            or sum(isinstance(part, OutboundMentionAll) for part in self.content) > 1
        ):
            raise ValueError
        return self


class FormattedMarkdown(BaseModel):
    """Carry explicitly formatted Markdown and an optional persisted reply target."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    markdown: str = Field(min_length=1, max_length=MAX_OUTBOUND_TEXT_LENGTH)
    reply_to: MessageRef | None = None


class ReplyThread(BaseModel):
    """Return bounded, explicitly linked sources from one reply tree."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    references: tuple[MessageRef, ...]
    complete: bool


class ReplyChainNode(BaseModel):
    """Describe one resolved ancestor or an explicit unavailable reply target."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    reference: MessageRef | None = None
    target: str
    state: Literal["resolved", "recalled", "cleared", "missing", "ambiguous", "unknown"]


class ReplyChain(BaseModel):
    """Return chronological ancestors and whether their chain is complete."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    ancestors: tuple[ReplyChainNode, ...]
    complete: bool


class MessageContent(BaseModel):
    """Describe detached text and structured parts before persistence."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    channel: ChannelKey
    direction: Literal["in", "out"]
    sender: str = Field(min_length=1, max_length=512)
    text: str = Field(max_length=65536)
    segments: tuple[Segment, ...] = Field(default=(), max_length=4096)
    external_id: str | None = Field(default=None, min_length=1, max_length=512)
    sender_kind: Literal["user", "bot", "unknown"] = "unknown"
    sender_bot_confirmed: bool = False
    sender_name: str | None = Field(default=None, max_length=512)
    sender_nickname: str | None = Field(default=None, max_length=512)
    sender_avatar: str | None = Field(default=None, max_length=2048)
    platform_role: str | None = Field(default=None, max_length=512)
    sender_title: str | None = Field(default=None, max_length=512)
    recipient: Identity | None = None
    origin: Origin = Field(default_factory=Origin)
    caused_by: MessageRef | None = None
    sent_at_ms: int | None = Field(default=None, ge=0)
    reply_to: str | None = Field(default=None, min_length=1, max_length=512)


class NewMessage(MessageContent):
    """Describe normalized facts and an optional raw observation for one write."""

    observation: Observation | None = None


class Message(MessageContent):
    """Return a committed message with a global cursor and conversation sequence."""

    id: int
    channel_id: int
    seq: int
    created_at_ms: int
    cleared: bool = False
    recalled: bool = False

    @property
    def ref(self) -> MessageRef:
        """Return an identity reference; consumers must still resolve its validity."""
        return MessageRef(id=self.id, channel_id=self.channel_id, seq=self.seq)


class NewRecall(BaseModel):
    """Describe confirmed native deletion evidence within an exact message scope."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    channel: ChannelKey
    external_id: str = Field(min_length=1, max_length=512)
    operator: str | None = Field(default=None, min_length=1, max_length=512)
    occurred_at_ms: int | None = Field(default=None, ge=0)
    observation: Observation


class Recall(BaseModel):
    """Return deletion evidence independently of message arrival and sequence."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: int
    channel_id: int
    channel: ChannelKey
    external_id: str
    kind: Literal["event", "api"]
    operator: str | None
    occurred_at_ms: int | None
    created_at_ms: int


class HistoryStorage(BaseModel):
    """Count retained message content inside the database without estimating bytes."""

    model_config = ConfigDict(frozen=True)
    observed_at_ms: int
    messages: int
    oldest_at_ms: int | None


class Recorded(BaseModel):
    """Distinguish a newly committed fact from an identical duplicate."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    message: Message
    created: bool


class Outbound(BaseModel):
    """Describe native acceptance independently from durable history linkage."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["sent", "failed", "unknown"]
    messages: tuple[MessageRef, ...] = ()
    code: str | None = None


class InteractionDelivery(BaseModel):
    """Describe one platform interaction separately from message delivery."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["accepted", "failed", "unknown"]
    interaction: Interaction | None = None
    code: str | None = None
