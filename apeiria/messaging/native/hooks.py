"""Observe supported platform messages through native NoneBot hooks."""

from collections.abc import Awaitable, Callable
from typing import Any, Protocol, runtime_checkable

from nonebot.adapters import Bot, Event
from nonebot.exception import IgnoredException
from nonebot.log import logger
from nonebot.message import event_preprocessor
from nonebot.typing import T_State

from apeiria.messaging.context import remember
from apeiria.messaging.origin import is_internal_input
from apeiria.messaging.ports import (
    ChannelCatalog,
    MessageReader,
    MessageService,
    ProfileWriter,
)
from apeiria.messaging.types import ChannelKey, InteractionRef, MessageRef, NewMessage

__all__ = ["install"]


@runtime_checkable
class PersistedMessageEvent(Protocol):
    """Expose an already committed message identity at a native adapter boundary."""

    messaging_ref: MessageRef | None
    messaging_channel: ChannelKey


async def _outgoing(
    bot: Bot, api: str, data: dict[str, Any], result: Any, messages: ChannelCatalog
) -> tuple[NewMessage, ...]:
    """Translate confirmed native results through the resolved platform boundary."""
    from apeiria.messaging.native.outbound import outgoing

    return await outgoing(bot, api, data, result, catalog=messages)


async def _associate_persisted_event(
    event: Event, state: T_State, messages: MessageReader
) -> bool:
    """Associate a committed event structurally, without importing its Adapter."""
    if not isinstance(event, PersistedMessageEvent):
        return False
    reference = event.messaging_ref
    saved = await messages.get(reference.id) if reference is not None else None
    if (
        saved is not None
        and saved.ref == reference
        and saved.channel == event.messaging_channel
    ):
        remember(state, saved.ref)
    return True


async def _record_incoming(
    bot: Bot, value: NewMessage, state: T_State, messages: MessageService
) -> None:
    """Record physical Bot output without presenting it as a new native input."""
    if value.direction != "out" or not value.sender_bot_confirmed:
        recorded = await messages.record(value)
        if isinstance(messages, ProfileWriter):
            try:
                from apeiria.messaging.adapters.registry import default_registry

                await default_registry.resolve(bot).observation.enrich(
                    bot, recorded.message, messages
                )
            except LookupError, ValueError:
                pass
            except Exception:  # noqa: BLE001 - profiles cannot block message history.
                logger.exception(
                    "Could not refresh profiles for {} {}",
                    bot.type,
                    recorded.message.channel_id,
                )
        remember(state, recorded.message.ref)
        return
    try:
        await messages.record(value)
    except Exception:  # noqa: BLE001 - an echo remains outgoing when observation fails.
        logger.exception(
            "Could not record outgoing echo {} for {}",
            value.external_id,
            value.channel,
        )
    reason = "physical Bot output is not native input"
    raise IgnoredException(reason)


async def receive(
    bot: Bot,
    event: Event,
    state: T_State,
    messages: MessageService,
    on_interaction: Callable[[InteractionRef], Awaitable[object]] | None = None,
) -> None:
    """Record and associate input while containing observer failures locally."""
    remember(state, None)
    if is_internal_input():
        return
    try:
        if await _associate_persisted_event(event, state, messages):
            return
        from apeiria.messaging.adapters.registry import default_registry
        from apeiria.messaging.native.ingress import incoming

        platform = default_registry.resolve(bot)
        recalls = (
            await platform.observation.incoming_recall(bot, event, messages)
            if platform.observation.supports("incoming_recall")
            else ()
        )
        for fact in recalls:
            await messages.recall(fact)
        interactions = (
            platform.observation.interaction_incoming(bot, event)
            if platform.observation.supports("interaction_incoming")
            else ()
        )
        for fact in interactions:
            recorded = await messages.record_interaction(fact)
            if (
                on_interaction is not None
                and fact.kind == "poke"
                and fact.source == "event"
                and fact.target_user == bot.self_id
            ):
                try:
                    await on_interaction(recorded.ref)
                except Exception:  # noqa: BLE001 - admission cannot block native plugins.
                    logger.exception(
                        "{} {} interaction {} was persisted but Harness admission "
                        "failed; the native event will continue without AI handling.",
                        bot.type,
                        bot.self_id,
                        recorded.id,
                    )
        value = await incoming(bot, event)
        if value is not None:
            await _record_incoming(bot, value, state, messages)
    except IgnoredException:
        raise
    except Exception:  # noqa: BLE001 - a failed observer must not stop native plugins.
        logger.exception(
            "{} {} input {} could not be recorded; plugin processing "
            "will continue with a gap in history. "
            "Check persistence and message conversion.",
            bot.type,
            bot.self_id,
            getattr(event, "message_id", getattr(event, "msg_id", None)),
        )


def install(
    messages: MessageService,
    *,
    on_interaction: Callable[[InteractionRef], Awaitable[object]] | None = None,
) -> None:
    """Bind native observers and an optional durable interaction admission callback.

    Args:
        messages: The application's Messaging owner.
        on_interaction: Optional Harness callback invoked after a Bot-directed poke
            event is persisted. Callback failures are logged without stopping the
            native event pipeline.
    """

    @event_preprocessor
    async def record(bot: Bot, event: Event, state: T_State) -> None:
        """Record supported input without making history a gate for normal plugins."""
        await receive(bot, event, state, messages, on_interaction)

    @Bot.on_called_api
    async def sent(
        bot: Bot,
        exception: Exception | None,
        api: str,
        data: dict[str, Any],
        result: Any,
    ) -> None:
        """Observe confirmed native effects without retrying failed persistence."""
        if exception is not None:
            return
        try:
            from apeiria.messaging.adapters.registry import default_registry

            platform = default_registry.resolve(bot)
            if platform.observation.supports("outgoing_recall"):
                for fact in await platform.observation.outgoing_recall(
                    bot, api, data, result, messages
                ):
                    await messages.recall(fact)
            for value in await _outgoing(bot, api, data, result, messages):
                await messages.record(value)
        except Exception:  # noqa: BLE001 - a failed observer cannot undo a send.
            logger.exception(
                "{} {} {} returned successfully but its effect could not be "
                "recorded. The platform action has not been undone; check "
                "persistence and the platform result, and do not replay the "
                "action merely to repair history.",
                bot.type,
                bot.self_id,
                api,
            )
