"""Register current-conversation communication tools."""

import nonebot

from apeiria.harness.actions.service import SendMessage
from apeiria.harness.tools.authoring import (
    DeliveryReceipt,
    InteractionReceipt,
    Notice,
    ToolContext,
    ToolRegistry,
    ToolResult,
)
from apeiria.messaging import (
    FormattedMarkdown,
    MessageDraft,
    OutboundMentionAll,
    OutboundText,
    PokeRequest,
    ReactionRequest,
)


async def _send_notice(arguments: SendMessage, context: ToolContext) -> Notice | None:
    if (
        arguments.text is None
        or arguments.reply_to is not None
        or nonebot.get_plugin_by_module_name("apeiria.plugins.sudo") is None
    ):
        return None
    from apeiria.plugins.sudo import submission_notice

    return await submission_notice(arguments.text, context)


async def _send(
    arguments: SendMessage, context: ToolContext
) -> ToolResult[DeliveryReceipt]:
    """Delegate to the already scoped and recorded delivery capability."""
    if arguments.text is not None and arguments.reply_to is None:
        if context.confirmed_notice is not None:
            from apeiria.plugins.sudo import execute_submission

            return await execute_submission(arguments.text, context)
        return await context.messages.send(arguments.text)
    if arguments.markdown is not None:
        return await context.messages.send(
            FormattedMarkdown(markdown=arguments.markdown, reply_to=arguments.reply_to)
        )
    content = (
        (OutboundText(type="text", text=arguments.text),)
        if arguments.text is not None
        else arguments.content
    )
    return await context.messages.send(
        MessageDraft(content=content or (), reply_to=arguments.reply_to)
    )


async def _react_message(
    arguments: ReactionRequest, context: ToolContext
) -> ToolResult[InteractionReceipt]:
    """Delegate one typed reaction to the scoped messaging sender."""
    return await context.interactions.react(arguments)


async def _poke_user(
    arguments: PokeRequest, context: ToolContext
) -> ToolResult[InteractionReceipt]:
    """Delegate one verified group poke to the scoped messaging sender."""
    return await context.interactions.poke(arguments)


def register(registry: ToolRegistry) -> None:
    """Declare the communication tools without starting model resources."""
    registry.tool(
        "send_message",
        effects="action",
        notice=_send_notice,
        review=lambda arguments: bool(
            arguments.content
            and any(isinstance(part, OutboundMentionAll) for part in arguments.content)
        ),
        description=(
            "Send one visible message to the current conversation. Use text for a "
            "plain literal message, markdown for the destination's declared native "
            "Markdown syntax, or structured content with text and a current-group "
            "member reference (platform:user_id). reply_to may cite a persisted "
            "message in this conversation. Use mention_all only when the current "
            "human request or scheduled task explicitly asks to notify every member; "
            "it requires automatic review and may be unavailable for this platform. "
            "A complete plain sudo command submits a reviewed sudo action "
            "when the plugin is loaded. In that case, delivery describes the "
            "notice, and sudo_dispatch_returned means the native handlers returned. "
            "Use their replies to verify the requested outcome. "
            "Ordinary assistant text is not sent. Do not blindly resend an unknown "
            "delivery."
        ),
    )(_send)
    registry.tool(
        "react_message",
        effects="action",
        description=(
            "Add or remove one supported QQ face reaction on a persisted message "
            "in this conversation. Use a cited message reference and a reaction "
            "such as qq:76. A reaction may stand alone; use it sparingly. "
            "Do not repeat an action whose result is unknown."
        ),
    )(_react_message)
    registry.tool(
        "poke_user",
        effects="action",
        description=(
            "Lightly poke one current-conversation user. In groups use the "
            "platform-qualified member from inspect_member; in private chats use "
            "the current peer. Never repeat unknown results."
        ),
    )(_poke_user)
