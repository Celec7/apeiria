"""Expose one internal message transport over existing UniSeg exporters."""

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any, cast, override

from nonebot import get_driver
from nonebot.adapters import Adapter, Bot, Event, Message, MessageSegment
from nonebot_plugin_alconna.uniseg import Reply, Target, Text, UniMessage, get_exporter
from nonebot_plugin_alconna.uniseg.adapters import BUILDER_MAPPING, EXPORTER_MAPPING
from nonebot_plugin_alconna.uniseg.builder import MessageBuilder
from nonebot_plugin_alconna.uniseg.exporter import MessageExporter
from nonebot_plugin_alconna.uniseg.fallback import FallbackStrategy
from nonebot_plugin_alconna.uniseg.segment import Segment
from nonebot_plugin_uninfo import Session
from nonebot_plugin_uninfo.adapters import INFO_FETCHER_MAPPING
from pydantic import ConfigDict

from apeiria.messaging import MessageError, get_messages
from apeiria.messaging.native.dispatch import DispatchObservation, dispatch
from apeiria.messaging.native.route import PhysicalRoute, bind_route
from apeiria.messaging.types import ChannelKey

if TYPE_CHECKING:
    from .resolve import Prepared

_NAME = "ApeiriaSudo"


class _Part(MessageSegment["_Message"]):
    """Carry universal message parts into NoneBot rule evaluation."""

    @classmethod
    @override
    def get_message_class(cls) -> type[_Message]:
        return _Message

    @classmethod
    def wrap(cls, part: Segment) -> _Part:
        """Preserve parts and expose literal text to NoneBot's trie."""
        if isinstance(part, Text):
            return cls("text", {"text": part.text, "part": part})
        return cls(part.type, {"part": part})

    @override
    def __str__(self) -> str:
        return str(self.data["part"])

    @override
    def is_text(self) -> bool:
        return self.type == "text"


class _Message(Message[_Part]):
    """Hold the native-facing view of one universal message."""

    @classmethod
    @override
    def get_segment_class(cls) -> type[_Part]:
        return _Part

    @staticmethod
    @override
    def _construct(msg: str) -> Iterable[_Part]:
        yield _Part.wrap(Text(msg))


class _Event(Event):
    """Expose a verified actor and execution target to generic matchers."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    reference: str
    target: Target
    session: Session
    message: _Message
    addressed: bool

    @override
    def get_type(self) -> str:
        return "message"

    @override
    def get_event_name(self) -> str:
        return "sudo"

    @override
    def get_event_description(self) -> str:
        return f"sudo {self.reference}"

    @override
    def get_message(self) -> _Message:
        return self.message

    @override
    def get_user_id(self) -> str:
        return self.session.user.id

    @override
    def get_session_id(self) -> str:
        return self.reference

    @override
    def is_tome(self) -> bool:
        return self.addressed


class _Adapter(Adapter):
    """Identify the internal transport to NoneBot and UniSeg."""

    @classmethod
    @override
    def get_name(cls) -> str:
        return _NAME

    @override
    async def _call_api(self, bot: Bot, api: str, **data: Any) -> Any:
        reason = f"sudo 不支持原生协议接口 {api}"
        raise NotImplementedError(reason)


def _parts(message: _Message) -> UniMessage:
    return UniMessage([part.data["part"] for part in message])


class _Bot(Bot):
    """Route default replies to the origin through the actual platform Bot."""

    def __init__(
        self,
        physical: Bot,
        reference: str,
        origin: Target,
        origin_channel: ChannelKey,
    ) -> None:
        super().__init__(_Adapter(get_driver()), reference)
        self.physical = physical
        self.origin = origin
        self.origin_channel = origin_channel
        self.open = True

    @override
    async def send(
        self, event: Event, message: str | Message | MessageSegment, **kwargs: Any
    ) -> Any:
        if isinstance(message, str):
            content = UniMessage.text(message)
        elif isinstance(message, _Part):
            content = _parts(_Message(message))
        elif isinstance(message, _Message):
            content = _parts(message)
        else:
            reason = "sudo 回复需要通用消息"
            raise MessageError(reason)
        return await self.deliver(event, content, **kwargs)

    async def deliver(
        self, target: Target | Event, content: UniMessage, **kwargs: Any
    ) -> Any:
        """Use the origin for implicit replies and retain explicit targets."""
        if not self.open:
            reason = "sudo 会话已关闭"
            raise MessageError(reason)
        if isinstance(target, _Event):
            content = await self._verify_replies(content, target.reference)
            target = self.origin
        if (
            not isinstance(target, Target)
            or target.self_id not in {None, self.physical.self_id}
            or target.adapter not in {None, self.physical.type}
        ):
            reason = "sudo 回复目标不属于当前 Bot"
            raise MessageError(reason)
        exporter = get_exporter(self.physical)
        if exporter is None:
            reason = "当前平台不支持通用发送"
            raise MessageError(reason)
        message = await content.export(self.physical, fallback=False)
        return await exporter.send_to(target, self.physical, message, **kwargs)

    async def _verify_replies(self, content: UniMessage, reference: str) -> UniMessage:
        output = UniMessage()
        for part in content:
            if not isinstance(part, Reply):
                output.append(part)
                continue
            native_id = self.origin.source if part.id == reference else part.id
            if native_id:
                for direction in ("in", "out"):
                    match = await get_messages().find(
                        self.origin_channel, direction=direction, external_id=native_id
                    )
                    if match is not None and not match.recalled and not match.cleared:
                        output.append(Reply(native_id))
                        break
        return output


class _Builder(MessageBuilder[_Part]):
    """Recover complete universal segment values from the internal representation."""

    @classmethod
    @override
    def get_adapter(cls) -> Any:
        return _NAME

    @override
    def generate(self, source: Sequence[_Part]) -> list[Segment]:
        return list(_parts(_Message(source)))


class _Exporter(MessageExporter[_Message]):
    """Expose the execution target for rules and the origin for default sending."""

    @classmethod
    @override
    def get_adapter(cls) -> Any:
        return _NAME

    @override
    def get_message_type(self) -> type[_Message]:
        return _Message

    @override
    def get_message_id(self, event: Event) -> str:
        if not isinstance(event, _Event):
            raise NotImplementedError
        return event.reference

    @override
    def get_target(self, event: Event, bot: Bot | None = None) -> Target:
        if not isinstance(event, _Event):
            raise NotImplementedError
        return event.target

    @override
    async def export(
        self,
        source: Sequence[Segment],
        bot: Bot | None,
        fallback: bool | FallbackStrategy,
    ) -> _Message:
        return _Message([_Part.wrap(part) for part in source])

    @override
    async def send_to(
        self, target: Target | Event, bot: Bot, message: Message, **kwargs: Any
    ) -> Any:
        if not isinstance(bot, _Bot) or not isinstance(message, _Message):
            raise NotImplementedError
        return await bot.deliver(target, _parts(message), **kwargs)


class _Sessions:
    """Project the resolved session for Uninfo dependencies."""

    async def fetch(self, bot: Bot, event: Event) -> Session:
        """Return the session associated with the active internal event."""
        if not isinstance(bot, _Bot) or not bot.open or not isinstance(event, _Event):
            raise NotImplementedError
        return event.session


def install_bridge() -> None:
    """Register a single internal UniSeg and Uninfo bridge."""
    BUILDER_MAPPING[_NAME] = _Builder()
    EXPORTER_MAPPING[_NAME] = _Exporter()
    INFO_FETCHER_MAPPING[_NAME] = cast("Any", _Sessions())


async def dispatch_message(
    prepared: Prepared,
    reference: str,
) -> DispatchObservation:
    """Dispatch one isolated event using a verified physical route."""
    event = _Event(
        reference=reference,
        target=prepared.target,
        session=prepared.session,
        message=_Message([_Part.wrap(part) for part in prepared.message]),
        addressed=prepared.addressed,
    )
    bot = _Bot(prepared.bot, reference, prepared.origin, prepared.source.channel)
    try:
        with bind_route(
            bot, event, PhysicalRoute(prepared.bot, prepared.target_channel)
        ):
            return await dispatch(bot, event, reference)
    finally:
        bot.open = False
