"""Admit persisted native cues through a conventionally last passive Matcher."""

import sys

from nonebot import get_driver, get_plugin_config, on_message
from nonebot.adapters import Event
from nonebot.log import logger
from nonebot.rule import Rule
from nonebot.typing import T_State

from apeiria.harness import HarnessError, InputCue, get_harness
from apeiria.messaging import (
    Message,
    MessageError,
    MessageReader,
    is_internal_input,
    mentions,
    message_ref,
)
from apeiria.messaging.accessors import get_messages

from .config import Config

options = get_plugin_config(Config).ai
prefixes = tuple(
    sorted(
        options.prefixes
        if options.prefixes is not None
        else get_driver().config.command_start,
        key=len,
        reverse=True,
    )
)


async def candidate(state: T_State) -> bool:
    """Require an enabled Harness and a committed real input before native checks."""
    if message_ref(state) is None or is_internal_input():
        return False
    try:
        return get_harness().enabled
    except HarnessError:
        return False


fallback = on_message(rule=Rule(candidate), priority=sys.maxsize, block=False)


async def _cue(
    message: Message, messages: MessageReader, *, addressed: bool
) -> InputCue:
    """Classify actual persisted scope and explicit relations without altering facts."""
    if message.channel.kind == "private":
        return "direct"
    if addressed or any(
        mention.kind == "user"
        and mention.namespace == "id"
        and mention.target == message.channel.bot
        and len(mention.path) == 1
        for mention in mentions(message).value
    ):
        return "addressed"
    quoted = await messages.quoted(message.ref)
    if (
        quoted is not None
        and quoted.direction == "out"
        and quoted.sender_kind == "bot"
        and quoted.sender == message.channel.bot
    ):
        return "addressed"
    return "ambient"


@fallback.handle()
async def accept(event: Event, state: T_State) -> None:
    """Classify durable facts after native permission, policy and blocking checks."""
    reference = message_ref(state)
    if reference is None:
        return
    try:
        if not get_harness().enabled:
            return
        messages = get_messages()
        message = await messages.resolve(reference)
        if (
            message.direction != "in"
            or message.sender_kind != "user"
            or message.origin.kind not in {"human", "unknown"}
        ):
            return
        cue = await _cue(message, messages, addressed=event.is_tome())
        await get_harness().submit(reference, cue=cue, prefixes=prefixes)
    except HarnessError, MessageError:
        logger.debug("AI skipped unavailable or ineligible message {}", reference.id)
    except Exception as exc:  # noqa: BLE001 - contain a native observer failure.
        logger.error(
            "AI admission could not be confirmed for message {} ({}); "
            "inspect its facts before retrying",
            reference.id,
            type(exc).__name__,
        )
