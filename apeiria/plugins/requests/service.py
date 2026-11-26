"""Own finite native request workflows independently of application services."""

import asyncio
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any

import nonebot
from nonebot.log import logger
from pydantic import ValidationError

from apeiria.messaging.adapters.request_contracts import (
    Decision,
    ExpiredError,
    Incoming,
    RefusedError,
    RequestError,
    ResolvedError,
)
from apeiria.superusers.request_targets import targets

from . import render
from .config import Config
from .models import Notice, Request, State
from .store import PRUNE_BATCH, RETENTION_MS, Store, now

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event

    from apeiria.superusers.service import Superusers

SUPPORTED = {"~onebot.v11", "~milky", "~satori", "~qq"}


def boundary(bot: Bot) -> Any:
    """Resolve the narrow native request facet."""
    from apeiria.messaging.adapters.registry import default_registry

    try:
        return default_registry.resolve(bot).requests
    except LookupError:
        return None


def platform_name(bot: Bot) -> str:
    """Read the canonical request platform namespace."""
    from apeiria.messaging.adapters.registry import platform_key

    return str(platform_key(bot))


API_TIMEOUT = 30
PROFILE_TIMEOUT = 3
FUTURE_TOLERANCE_MS = 60_000
FAILURE_ESCALATION = 5


class Requests:
    """Own admitted effects and join them before releasing the plugin database."""

    def __init__(self, store: Store) -> None:
        """Bind one local store without opening resources or a second runtime."""
        self.store = store
        self._superusers: Superusers | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._notices = asyncio.Lock()
        self._maintenance: asyncio.Task[None] | None = None
        self._accepting = False
        self._closing: asyncio.Task[None] | None = None

    def bind_superusers(self, authority: Superusers) -> None:
        """Bind the application authority used for native request recipients."""
        self._superusers = authority

    async def start(self) -> None:
        """Recover durable facts before admitting native events and commands."""
        await self.store.start()
        self._accepting = True
        self._maintenance = asyncio.create_task(self._maintain())

    async def close(self) -> None:
        """Join all accepted effects before releasing the SQLite process lease."""
        if self._closing is None:
            self._accepting = False
            self._closing = asyncio.create_task(self._close())
        cancelled = False
        while not self._closing.done():
            try:
                await asyncio.shield(self._closing)
            except asyncio.CancelledError:
                cancelled = True
        self._closing.result()
        if cancelled:
            raise asyncio.CancelledError

    async def _close(self) -> None:
        """Drain finite work even after transport callers have disappeared."""
        if self._maintenance is not None:
            self._maintenance.cancel()
            await asyncio.gather(self._maintenance, return_exceptions=True)
            self._maintenance = None
        await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
        await self.store.close()

    async def _maintain(self) -> None:
        """Clean completed records in bounded batches without replaying effects."""
        failures = 0
        while True:
            try:
                removed = await self.store.prune()
            except Exception as exc:  # noqa: BLE001 - retain facts, report maintenance.
                failures += 1
                if failures >= FAILURE_ESCALATION:
                    logger.opt(exception=exc).error(
                        "Completed request cleanup failed {} consecutive times",
                        failures,
                    )
                else:
                    logger.warning(
                        "Completed request cleanup failed {} consecutive times "
                        "({}); retrying",
                        failures,
                        type(exc).__name__,
                    )
                removed = 0
            else:
                failures = 0
            await asyncio.sleep(0 if removed == PRUNE_BATCH else 3600)

    async def own[T](self, work: Awaitable[T]) -> T:
        """Detach admitted work from transport cancellation while retaining failures."""
        if not self._accepting:
            if asyncio.iscoroutine(work):
                work.close()
            raise RequestError("请求管理当前不可用")
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return await asyncio.shield(task)

    def _done(self, task: asyncio.Task[Any]) -> None:
        """Observe failures independently of a cancelled event waiter."""
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.opt(exception=error).warning(
                "Request workflow stopped; inspect before retrying"
            )

    async def receive(self, bot: Bot, event: Event) -> Request | None:
        """Capture a native request before its optional automatic decision."""
        native = boundary(bot)
        if native is None:
            return None
        async with asyncio.timeout(API_TIMEOUT):
            incoming: Incoming | None = await native.incoming(bot, event)
        if incoming is None:
            return None
        options = nonebot.get_plugin_config(Config).requests
        destinations = targets(bot, self._superusers) if options.notify else ()
        if options.notify and not destinations:
            logger.warning("No same-platform superusers configured for request notices")
        fresh = -FUTURE_TOLERANCE_MS <= now() - incoming.occurred_at_ms <= RETENTION_MS
        if not fresh and not await self._old_request(bot, incoming):
            logger.warning(
                "Old request {} not admitted; verify on platform", incoming.identity
            )
            return None
        value, created = await self.store.capture(
            incoming,
            automatic=options.auto_approve and incoming.kind == "friend" and fresh,
            targets=destinations,
        )
        if created and value.automatic:
            decision = Decision(
                actor="自动处理", source="auto:" + value.id, action="approve"
            )
            value, _ = await self._decide(bot, value, decision)
        await self.flush(bot)
        return value

    async def _old_request(self, bot: Bot, incoming: Incoming) -> bool:
        """Require native proof before admitting an unrecorded old event."""
        try:
            await self.store.get(incoming.identity)
        except RequestError:
            if incoming.platform != "milky" or incoming.kind != "friend":
                return False
            native = boundary(bot)
            assert native is not None
            value = Request(
                **incoming.model_dump(), id=incoming.identity, created_at_ms=now()
            )
            try:
                async with asyncio.timeout(API_TIMEOUT):
                    await native.verify(bot, value)
            except Exception:  # noqa: BLE001 - old or replaced events cannot start a new effect.
                return False
        return True

    async def decide(
        self, bot: Bot, event: Event, prefix: str, action: str, note: str = ""
    ) -> tuple[Request, bool]:
        """Resolve operator input and source Bot before requesting a single effect."""
        native = boundary(bot)
        if native is None:
            raise RequestError("当前平台未接入申请处理")
        value = await self.store.get(prefix, platform=platform_name(bot))
        try:
            decision = Decision.model_validate(
                {
                    "actor": event.get_user_id(),
                    "source": native.source(bot, event),
                    "action": action,
                    "note": note,
                }
            )
        except ValidationError as exc:
            raise RequestError("审批参数无效，备注或理由最多4096个字符") from exc
        if action in {"approve", "reject"}:
            target = self._bot(value, bot)
            if target is None:
                raise RequestError("申请来源机器人当前离线，尚未执行")
            value, _ = await self._decide(target, value, decision)
        else:
            value = await self.store.reconcile(value.id, decision)
        attempted = await self.flush(bot)
        private = native.reply(event) is not None or _private(bot, event)
        return value, private and (
            value.id,
            platform_name(bot),
            bot.self_id,
            event.get_user_id(),
        ) in attempted

    async def _decide(
        self, bot: Bot, value: Request, decision: Decision
    ) -> tuple[Request, bool]:
        """Commit intent before effects and distinguish refusal from uncertainty."""
        value, claimed = await self.store.claim(value.id, decision)
        if not claimed:
            return value, False
        state: State = "approved" if decision.action == "approve" else "rejected"
        error = None
        actor = None
        cancelled = None
        try:
            native = boundary(bot)
            assert native is not None
            _validate(bot, value)
            async with asyncio.timeout(API_TIMEOUT):
                await native.apply(bot, value, decision)
        except ResolvedError as exc:
            state = exc.state
            actor = "平台"
        except ExpiredError as exc:
            state, error = "expired", str(exc)
            actor = "平台"
        except RefusedError as exc:
            state, error = "failed", str(exc)
        except (Exception, asyncio.CancelledError) as exc:  # noqa: BLE001 - uncertain effects are never replayed.
            if isinstance(exc, asyncio.CancelledError):
                cancelled = exc
            logger.exception("Request {} approval result unknown; no retry", value.id)
            state, error = "unknown", "平台未确认审批结果，请先核对，勿直接重试"
        result = await self.store.finish(value.id, state, error=error, actor=actor)
        if cancelled is not None:
            raise cancelled
        return result, True

    def _bot(self, value: Request, current: Bot | None = None) -> Bot | None:
        """Select the retained source account without falling back to another Bot."""
        candidate = (
            current
            if current and current.self_id == value.bot
            else nonebot.get_bots().get(value.bot)
        )
        return (
            candidate
            if candidate is not None
            and boundary(candidate)
            and (platform_name(candidate) == value.platform)
            else None
        )

    async def flush(self, current: Bot | None = None) -> set[tuple[str, str, str, str]]:
        """Attempt only never-started notices and retain each recipient's outcome."""
        attempted = set()
        async with self._notices:
            described = set()
            for pending in await self.store.waiting():
                notice = pending
                value = await self.store.get(notice.request)
                bot = self._bot(value, current)
                if bot is None:
                    continue
                if notice.stage == "initial":
                    if value.id not in described:
                        value = await self._describe(bot, value)
                        described.add(value.id)
                    notice = notice.model_copy(update={"revision": value.revision})
                text = render.notification(
                    value, await self.store.abbreviate(value.id), notice
                )
                if await self._notify(bot, notice, text):
                    attempted.add((value.id, value.platform, value.bot, notice.target))
        return attempted

    async def _notify(self, bot: Bot, notice: Notice, text: str) -> bool:
        """Claim and settle one finite send before propagating cancellation."""
        native = boundary(bot)
        assert native is not None
        if not await self.store.claim_notice(notice):
            return False
        messages, state, error = (), "unknown", None
        cancelled = None
        try:
            async with asyncio.timeout(API_TIMEOUT):
                messages = await native.notify(bot, notice.target, text)
            if messages:
                state = "sent"
        except RefusedError as exc:
            state, error = "failed", str(exc)
        except (Exception, asyncio.CancelledError) as exc:  # noqa: BLE001 - unknown delivery must not be resent.
            if isinstance(exc, asyncio.CancelledError):
                cancelled = exc
            logger.exception(
                "Request {} notice result unknown; no resend", notice.request
            )
        await self.store.finish_notice(
            notice.model_copy(
                update={
                    "messages": messages,
                    "state": state,
                    "error": error,
                }
            )
        )
        if state != "sent":
            logger.warning(
                "Request {} {} notice to {} is {}; inspect before resend",
                notice.request,
                notice.stage,
                notice.target,
                state,
            )
        if cancelled is not None:
            raise cancelled
        return True

    async def _describe(self, bot: Bot, value: Request) -> Request:
        """Use bounded optional Uninfo queries only when a notice needs names."""
        from nonebot_plugin_uninfo import SceneType, get_interface

        user_name, group_name = value.user_name, value.group_name
        interface = get_interface(bot)
        if interface is None:
            return value
        try:
            async with asyncio.timeout(PROFILE_TIMEOUT):
                if value.user and not user_name:
                    user = await interface.get_user(value.user)
                    user_name = (user.nick or user.name) if user else None
                if value.group and not group_name:
                    group = await interface.get_scene(SceneType.GROUP, value.group)
                    group_name = group.name if group else None
        except Exception:  # noqa: BLE001 - optional metadata cannot block an application.
            logger.debug(
                "Request {} display lookup unavailable; IDs retained", value.id
            )
        return await self.store.describe(value.id, user_name, group_name)


def _private(bot: Bot, event: Event) -> bool:
    """Read current conversation privacy without querying user or group profiles."""
    from nonebot_plugin_alconna.uniseg import get_target

    try:
        return bool(get_target(event, bot).private)
    except Exception:  # noqa: BLE001 - unknown scenes cannot suppress direct feedback.
        return False


def _validate(bot: Bot, value: Request) -> None:
    """Refuse wrong accounts and unverifiable old native requests before effects."""
    if value.platform != platform_name(bot) or value.bot != bot.self_id:
        raise RefusedError("申请来源机器人不一致，未执行")
    age = now() - value.occurred_at_ms
    if age < -FUTURE_TOLERANCE_MS or (value.platform != "milky" and age > RETENTION_MS):
        raise RefusedError("申请时间无法核实，请在平台处理后登记结果")
