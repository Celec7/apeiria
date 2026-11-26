"""Own named conversations, idempotent input and native dispatch settlement."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal, cast

from nonebot.log import logger
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from apeiria.db import DbWriteGate
from apeiria.db.models import (
    ChannelRow,
    MessageRow,
    WebChatConversationRow,
    WebChatDispatchRow,
)
from apeiria.messaging import (
    MAX_PAGE_SIZE,
    AttachmentStore,
    ChannelKey,
    Identity,
    Message,
    MessageClearedError,
    MessageConflictError,
    MessageService,
    NewMessage,
    Origin,
    Segment,
)
from apeiria.messaging.attachments import AttachmentError
from apeiria.messaging.native.observation import snapshot
from apeiria.webchat.types import (
    BOT_ID,
    MAX_NAME_LENGTH,
    ChatError,
    ChatUnavailableError,
    Conversation,
    Dispatch,
    DispatchStatus,
    NewConversation,
    Send,
    Sent,
)

MAX_PENDING = 64


class Chat:
    """Accept input once and retain ownership when an HTTP caller disconnects."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: MessageService,
        attachments: AttachmentStore,
        receive: Callable[[Message], Awaitable[None]],
        *,
        shutdown_timeout: float = 30,
        dispatch_timeout: float = 300,
    ) -> None:
        """Bind persistence and the adapter's detached-message ingress."""
        self._gate = gate
        self._messages = messages
        self._attachments = attachments
        self._receive = receive
        self._shutdown_timeout = shutdown_timeout
        self._dispatch_timeout = dispatch_timeout
        self._tasks: set[asyncio.Task[object]] = set()
        self._accepting = False
        self._conversations = asyncio.Lock()

    async def start(self) -> None:
        """Expose interrupted and unclaimed input as unknown without replaying it."""
        if self._accepting:
            return
        await self._reconcile()
        self._accepting = True

    async def _reconcile(self) -> None:
        """Resolve abandoned claims and record gaps without replaying native work."""
        async with self._gate.write() as session:
            interrupted = tuple(
                await session.scalars(
                    update(WebChatDispatchRow)
                    .where(WebChatDispatchRow.status == "dispatching")
                    .values(status="unknown")
                    .returning(WebChatDispatchRow.message_id)
                )
            )
            unclaimed = tuple(
                await session.scalars(
                    select(MessageRow.id)
                    .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
                    .outerjoin(
                        WebChatDispatchRow,
                        WebChatDispatchRow.message_id == MessageRow.id,
                    )
                    .where(
                        ChannelRow.platform == "webchat",
                        MessageRow.direction == "in",
                        MessageRow.external_id.is_not(None),
                        WebChatDispatchRow.message_id.is_(None),
                    )
                )
            )
            if unclaimed:
                session.add_all(
                    WebChatDispatchRow(message_id=message_id, status="unknown")
                    for message_id in unclaimed
                )
        if interrupted:
            logger.warning(
                "WebChat dispatches {} remain unknown; "
                "review their message history before submitting new requests",
                interrupted,
            )
        if unclaimed:
            logger.warning(
                "WebChat input {} had no dispatch claim; "
                "marked unknown without replaying native work",
                unclaimed,
            )

    async def close(self) -> None:
        """Stop admission, bound native processing and mark overdue work unknown."""
        self._accepting = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._shutdown_timeout
        while self._tasks:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            await asyncio.wait(tuple(self._tasks), timeout=remaining)
        overdue = tuple(self._tasks)
        for task in overdue:
            task.cancel()
        if overdue:
            await asyncio.gather(*overdue, return_exceptions=True)
        await self._reconcile()

    async def create(self, definition: NewConversation) -> Conversation:
        """Create a stable native destination without a separate simulated user."""
        async with self._conversations:
            existing = await self.get(definition.id)
            if existing is not None:
                if existing.name != definition.name or existing.kind != definition.kind:
                    reason = "对话标识已用于不同的名称或模式"
                    raise ChatError(reason)
                return existing
            channel = await self._messages.ensure_channel(definition.key)
            async with self._gate.write() as session:
                row = WebChatConversationRow(
                    **definition.model_dump(), channel_id=channel.id, archived=False
                )
                session.add(row)
                return _conversation(row)

    async def get(self, conversation_id: str) -> Conversation | None:
        """Read a conversation, including archived metadata, without creating it."""
        async with self._gate.read() as session:
            row = await session.get(WebChatConversationRow, conversation_id)
            return _conversation(row) if row is not None else None

    async def from_channel(self, channel_id: int) -> Conversation | None:
        """Resolve a native reply to its explicitly recorded conversation."""
        values = await self.from_channels((channel_id,))
        return values[0] if values else None

    async def from_channels(
        self, channel_ids: tuple[int, ...]
    ) -> tuple[Conversation, ...]:
        """Resolve names for one channel page, including archived conversations."""
        if not channel_ids:
            return ()
        if len(channel_ids) > MAX_PAGE_SIZE:
            raise ChatError("会话标识过多")
        async with self._gate.read() as session:
            rows = await session.scalars(
                select(WebChatConversationRow).where(
                    WebChatConversationRow.channel_id.in_(channel_ids)
                )
            )
            return tuple(_conversation(row) for row in rows)

    async def conversations(
        self,
        *,
        after: str = "",
        limit: int = 100,
        kind: str | None = None,
        target: str | None = None,
        archived: bool = False,
        query: str = "",
    ) -> tuple[Conversation, ...]:
        """List a bounded page of actual conversations in stable identifier order."""
        if (
            not 1 <= limit <= MAX_PAGE_SIZE
            or kind not in {None, "private", "group"}
            or len(query) > MAX_NAME_LENGTH
        ):
            reason = "对话筛选或分页参数无效"
            raise ChatError(reason)
        statement = select(WebChatConversationRow).where(
            WebChatConversationRow.id > after,
            WebChatConversationRow.archived.is_(archived),
        )
        if kind is not None:
            statement = statement.where(WebChatConversationRow.kind == kind)
        if target is not None:
            statement = statement.where(WebChatConversationRow.id == target)
        if query:
            statement = statement.where(
                WebChatConversationRow.name.icontains(query, autoescape=True)
            )
        async with self._gate.read() as session:
            rows = await session.scalars(
                statement.order_by(WebChatConversationRow.id).limit(limit)
            )
            return tuple(_conversation(row) for row in rows)

    async def rename(self, conversation_id: str, name: str) -> Conversation:
        """Change only a conversation title, preserving its route and history."""
        async with self._conversations, self._gate.write() as session:
            row = await session.get(WebChatConversationRow, conversation_id)
            if row is None:
                raise ChatError("对话不存在")
            row.name = name
            return _conversation(row)

    async def set_archived(
        self, conversation_id: str, *, archived: bool
    ) -> Conversation:
        """Stop new input or restore a conversation without replaying old work."""
        async with self._conversations, self._gate.write() as session:
            row = await session.get(WebChatConversationRow, conversation_id)
            if row is None:
                raise ChatError("对话不存在")
            row.archived = archived
            return _conversation(row)

    async def send(self, request: Send) -> Sent:
        """Persist and claim one request, returning before native handlers finish.

        Request identities are scoped to the selected conversation. Identical
        retries return the stored message and never repeat a claimed dispatch.
        """
        if not self._accepting or len(self._tasks) >= MAX_PENDING:
            reason = "WebChat 暂不可用或正在处理过多请求，请稍后重试原请求"
            raise ChatUnavailableError(reason)
        task = asyncio.create_task(self._admit(request))
        self._track(task)
        return await asyncio.shield(task)

    async def result(self, message_id: int) -> Sent | None:
        """Read the persistent result without restarting incomplete processing."""
        message = await self._messages.get(message_id)
        if (
            message is None
            or message.channel.platform != "webchat"
            or message.direction != "in"
        ):
            return None
        async with self._gate.read() as session:
            row = await session.get(WebChatDispatchRow, message_id)
            status = row.status if row is not None else "recorded"
        return Sent(
            message=message,
            status=cast("DispatchStatus", status),
        )

    async def dispatches(self, message_ids: tuple[int, ...]) -> tuple[Dispatch, ...]:
        """Read a bounded batch of claimed outcomes without reloading message bodies."""
        async with self._gate.read() as session:
            rows = await session.scalars(
                select(WebChatDispatchRow).where(
                    WebChatDispatchRow.message_id.in_(message_ids)
                )
            )
            return tuple(
                Dispatch(
                    message_id=row.message_id, status=cast("DispatchStatus", row.status)
                )
                for row in rows
            )

    async def _admit(self, request: Send) -> Sent:
        """Validate the identity, commit input, and claim native dispatch once."""
        async with self._conversations:
            conversation = await self.get(request.conversation_id)
            if conversation is None:
                raise ChatError("对话不存在")
            key = conversation.key
            existing = await self._messages.find(
                key, direction="in", external_id=str(request.request_id)
            )
            if existing is not None and existing.cleared:
                raise MessageClearedError(
                    "该输入历史已清理，原请求不会重新派发；请核对已有分发状态"
                )
            if existing is None:
                if conversation.archived:
                    raise ChatError("对话已归档，无法发送新消息")
                await self._check_input(request, key)
                sender_name = "用户"
            if existing is not None:
                sender_name = existing.sender_name
                identities = tuple(
                    str(part.data["id"])
                    for part in existing.segments
                    if part.type in {"image", "file"}
                )
                if (
                    existing.sender != conversation.id
                    or existing.text != request.text
                    or identities != request.attachments
                    or existing.reply_to
                    != (str(request.reply_to) if request.reply_to is not None else None)
                    or any(
                        part.type == "at" and part.data.get("id") == BOT_ID
                        for part in existing.segments
                    )
                    != (request.to_me and conversation.kind == "group")
                ):
                    reason = "请求标识已用于不同的消息内容"
                    raise MessageConflictError(reason)
                segments = existing.segments
            else:
                segments = await self._segments(
                    request, group=conversation.kind == "group"
                )
            try:
                recorded = await self._messages.record(
                    NewMessage(
                        channel=key,
                        direction="in",
                        sender=conversation.id,
                        sender_kind="user",
                        sender_name=sender_name,
                        recipient=Identity(
                            id=conversation.id
                            if conversation.kind == "group"
                            else BOT_ID,
                            kind="group" if conversation.kind == "group" else "bot",
                        ),
                        origin=Origin(kind="human"),
                        reply_to=str(request.reply_to)
                        if request.reply_to is not None
                        else None,
                        observation=snapshot(
                            "event", {"submission": request.model_dump(mode="json")}
                        ),
                        text=request.text,
                        segments=tuple(segments),
                        external_id=str(request.request_id),
                    )
                )
            except IntegrityError as exc:
                reason = "附件已不可用，请重新上传"
                raise ChatError(reason) from exc
            message = recorded.message
            async with self._gate.write() as session:
                row = await session.get(WebChatDispatchRow, message.id)
                claimed = row is None
                if claimed:
                    session.add(
                        WebChatDispatchRow(message_id=message.id, status="dispatching")
                    )
            if claimed:
                self._track(asyncio.create_task(self._dispatch(message)))
            result = await self.result(message.id)
            assert result is not None
            return result

    async def _check_input(self, request: Send, channel: ChannelKey) -> None:
        """Require a reply to belong to this conversation's existing history."""
        if request.reply_to is not None:
            reference = await self._messages.get(request.reply_to)
            if reference is None or reference.channel != channel:
                reason = "回复引用不属于当前 WebChat 对话"
                raise ChatError(reason)

    async def _segments(self, request: Send, *, group: bool) -> tuple[Segment, ...]:
        """Resolve submitted file identities into immutable structured message parts."""
        segments: list[Segment] = []
        if request.reply_to is not None:
            segments.append(Segment(type="reply", data={"id": str(request.reply_to)}))
        if request.to_me and group:
            segments.append(Segment(type="at", data={"id": BOT_ID}))
        if request.attachments or segments:
            if request.text:
                segments.append(Segment(type="text", data={"text": request.text}))
            try:
                for identity in request.attachments:
                    value = await self._attachments.read(identity)
                    segments.append(
                        Segment(
                            type="image"
                            if value.media_type.startswith("image/")
                            else "file",
                            data={
                                "id": value.id,
                                "name": value.name,
                                "size": value.size,
                                "media_type": value.media_type,
                            },
                        )
                    )
            except AttachmentError as exc:
                raise ChatError(str(exc)) from exc
            except OSError as exc:
                logger.exception("WebChat attachment storage unavailable")
                reason = "附件存储暂时不可用，请检查应用日志"
                raise ChatUnavailableError(reason) from exc
        return tuple(segments)

    async def _dispatch(self, message: Message) -> None:
        """Run the native chain within a bound and retain uncertainty on failure."""
        try:
            async with asyncio.timeout(self._dispatch_timeout):
                await self._receive(message)
        except TimeoutError:
            logger.warning(
                "WebChat dispatch {} exceeded {} seconds; effects remain unknown",
                message.id,
                self._dispatch_timeout,
            )
            await self._settle(message.id, "unknown")
        except asyncio.CancelledError:
            await self._settle(message.id, "unknown")
            raise
        except Exception:  # noqa: BLE001 - preserve uncertain plugin effects.
            logger.exception(
                "WebChat dispatch {} failed; effects remain unknown", message.id
            )
            await self._settle(message.id, "unknown")
        else:
            await self._settle(message.id, "processed")

    async def _settle(self, message_id: int, status: str) -> None:
        """Persist the outcome of a claimed dispatch without touching message facts."""
        async with self._gate.write() as session:
            await session.execute(
                update(WebChatDispatchRow)
                .where(WebChatDispatchRow.message_id == message_id)
                .values(status=status)
            )

    def _track(self, task: asyncio.Task[object]) -> None:
        """Own accepted work and surface persistence failures independently of HTTP."""
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task[object]) -> None:
        """Release completed work and report failures without detached task warnings."""
        self._tasks.discard(task)
        if (
            not task.cancelled()
            and (error := task.exception()) is not None
            and not isinstance(error, (ChatError, MessageConflictError))
        ):
            logger.opt(exception=error).error(
                "WebChat accepted request failed; "
                "retry its original identity to inspect persisted state"
            )


def _conversation(row: WebChatConversationRow) -> Conversation:
    """Detach metadata without exposing the ORM or duplicating message history."""
    return Conversation(
        id=row.id,
        name=row.name,
        kind=cast("Literal['private', 'group']", row.kind),
        channel_id=row.channel_id,
        archived=bool(row.archived),
    )
