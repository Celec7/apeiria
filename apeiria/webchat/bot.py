"""Send native plugin replies through the WebChat adapter API boundary."""

from typing import Any

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters import Event as BaseEvent
from nonebot.adapters import Message as BaseMessage
from nonebot.adapters import MessageSegment as BaseSegment

from apeiria.webchat.event import Event
from apeiria.webchat.message import Message, MessageSegment


class Bot(BaseBot):
    """Provide ordinary NoneBot send semantics backed by persistent messages."""

    async def send(
        self,
        event: BaseEvent,
        message: str | BaseMessage | BaseSegment,
        **kwargs: Any,
    ) -> dict[str, str]:
        """Persist a structured reply via call_api so native API hooks also execute."""
        if not isinstance(event, Event):
            reason = "WebChat Bot 需要 WebChat Event"
            raise TypeError(reason)
        if kwargs:
            reason = "WebChat 当前不支持额外发送选项"
            raise NotImplementedError(reason)
        return await self._send(message, channel_id=event.channel_id)

    async def send_private(
        self, user_id: str, message: str | BaseMessage | BaseSegment
    ) -> dict[str, str]:
        """Send to an existing simulated private conversation through native hooks."""
        return await self._send(message, user_id=user_id)

    async def send_group(
        self, group_id: str, message: str | BaseMessage | BaseSegment
    ) -> dict[str, str]:
        """Send to an existing simulated group through the same native API boundary."""
        return await self._send(message, group_id=group_id)

    async def _send(
        self, message: str | BaseMessage | BaseSegment, **destination: Any
    ) -> dict[str, str]:
        """Normalize supported native content for either explicit destination form."""
        if isinstance(message, (str, Message, MessageSegment)):
            value = Message(message)
        elif (isinstance(message, BaseSegment) and message.is_text()) or (
            isinstance(message, BaseMessage) and all(part.is_text() for part in message)
        ):
            value = Message(str(message))
        else:
            reason = "WebChat 需要自己的附件消息段"
            raise TypeError(reason)
        if any(
            part.type not in {"text", "image", "file", "at", "reply"} for part in value
        ):
            reason = "WebChat 不支持该消息段"
            raise NotImplementedError(reason)
        rich = any(not part.is_text() for part in value)
        return await self.call_api(
            "send_message",
            **destination,
            text=value.extract_plain_text(),
            segments=[{"type": part.type, "data": dict(part.data)} for part in value]
            if rich
            else [],
        )
