"""Register history, reply-trace and member lookup tools."""

from apeiria.harness.tools.authoring import (
    Err,
    Ok,
    ToolContext,
    ToolFailure,
    ToolRegistry,
    ToolResult,
    bind,
)
from apeiria.messaging import (
    MemberProfile,
    media,
    mentions,
)
from apeiria.retrieval import HistorySearch, HistoryStatistics
from apeiria.retrieval.index import Retrieval

from .models import (
    MAX_MEMBER_MATCHES,
    MAX_TRACE_TEXT,
    AnalyzeHistory,
    HistoryMessageRead,
    InspectMember,
    MemberLookup,
    MemberMatch,
    MessageTraits,
    ReadHistory,
    SearchHistory,
    SenderDetails,
    ThreadAncestor,
    ThreadTrace,
    TraceThread,
)


async def _search_history(
    arguments: SearchHistory, context: ToolContext, retrieval: Retrieval
) -> ToolResult[HistorySearch]:
    """Search only the channel supplied by the trusted execution context."""
    result = await retrieval.search(
        context.channel.id,
        arguments.query,
        limit=arguments.limit,
        deadline=context.deadline,
    )
    return Ok(result)


async def _analyze_history(
    arguments: AnalyzeHistory, context: ToolContext, retrieval: Retrieval
) -> ToolResult[HistoryStatistics]:
    """Evaluate only prior messages and derive the subject from valid Run inputs."""
    result = await retrieval.statistics(
        context.channel.id, arguments.query, inputs=context.inputs
    )
    return Ok(result)


async def _read_history(
    arguments: ReadHistory, context: ToolContext
) -> ToolResult[HistoryMessageRead]:
    """Inspect one cited message without exposing invalidated content or URLs."""
    message = await context.messages.inspect(arguments.reference)
    end = min(len(message.text), arguments.start + arguments.length)
    mention_projection = mentions(message)
    media_projection = media(message)
    text = (
        None
        if message.cleared or message.recalled
        else message.text[arguments.start : end]
    )
    return Ok(
        HistoryMessageRead(
            reference=arguments.reference,
            sender_details=SenderDetails(
                id=message.sender,
                name=message.sender_name,
                nickname=message.sender_nickname,
                platform_role=message.platform_role,
                title=message.sender_title,
                identity_class=(
                    "confirmed_bot" if message.sender_bot_confirmed else "normal"
                ),
                agent_role=context.messages.role_for(message),
            ),
            message_traits=MessageTraits(
                has_mentions=tuple(
                    mention.target or mention.kind
                    for mention in mention_projection.value
                ),
                has_media=tuple(
                    item.model_dump(mode="json", exclude={"url"})
                    for item in media_projection.value
                ),
                is_recalled=message.recalled,
                is_cleared=message.cleared,
                traits_complete=(
                    mention_projection.state == "complete"
                    and media_projection.state == "complete"
                ),
            ),
            created_at_ms=message.created_at_ms,
            text=text,
            start=arguments.start,
            next=end if text is not None and end < len(message.text) else None,
            total=None if text is None else len(message.text),
        )
    )


async def _trace_thread(
    arguments: TraceThread, context: ToolContext
) -> ToolResult[ThreadTrace]:
    """Return bounded chronological reply ancestry with invalidation placeholders."""
    chain = await context.messages.thread(arguments.reference, arguments.max_depth)
    ancestors = []
    for node in chain.ancestors:
        item = ThreadAncestor(
            reference=node.reference,
            target=node.target,
            state=node.state,
        )
        if node.reference is not None:
            message = await context.messages.inspect(node.reference)
            item = item.model_copy(
                update={
                    "sender_name": message.sender_name,
                    "platform_role": message.platform_role,
                    "text": (
                        None
                        if message.cleared or message.recalled
                        else message.text[:MAX_TRACE_TEXT]
                    ),
                    "text_truncated": (
                        not message.cleared
                        and not message.recalled
                        and len(message.text) > MAX_TRACE_TEXT
                    ),
                    "sent_at_ms": message.sent_at_ms,
                }
            )
        ancestors.append(item)
    return Ok(ThreadTrace(ancestors=tuple(ancestors), complete=chain.complete))


async def _inspect_member(
    arguments: InspectMember,
    context: ToolContext,
) -> ToolResult[MemberLookup]:
    """Match current-group members through the bound Messaging snapshot."""
    if context.channel.kind != "group":
        return Err(
            ToolFailure(
                code="member_scope_unavailable",
                message="成员资料仅在群聊中可查询",
            )
        )
    directory = await context.messages.members()
    if not directory.available:
        return Ok(
            MemberLookup(
                matched=(),
                complete=False,
                limits=("member_directory_unavailable",),
            )
        )
    query = " ".join(arguments.query.split()).casefold()
    ranked: list[tuple[int, str, MemberProfile]] = []
    for member in directory.members:
        values = (
            member.id,
            member.card,
            member.name,
            member.platform_role,
        )
        normalized = tuple(
            " ".join(value.split()).casefold() for value in values if value
        )
        if not any(query in value for value in normalized):
            continue
        score = 2 if any(query == value for value in normalized) else 1
        ranked.append((score, member.id, member))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    matched = [member for _, _, member in ranked[:MAX_MEMBER_MATCHES]]
    complete = directory.complete and len(ranked) <= MAX_MEMBER_MATCHES
    return Ok(
        MemberLookup(
            matched=tuple(
                MemberMatch(
                    id=f"{context.channel.platform}:{member.id}",
                    name=member.name,
                    card=member.card,
                    platform_role=member.platform_role,
                )
                for member in matched
            ),
            complete=complete,
            limits=() if complete else ("member_results_truncated",),
        )
    )


def register(
    registry: ToolRegistry,
    retrieval: Retrieval,
) -> None:
    """Declare history and member tools behind the bound retrieval owner."""
    registry.tool(
        "search_history",
        effects="read",
        description=(
            "Search the current conversation with keyword ranking and exact phrase "
            "matching. Results include current MessageRef citations and bounded "
            "excerpts. Check complete postings_truncated and query_truncated before "
            "treating an empty result as absence."
        ),
    )(bind(_search_history, retrieval=retrieval))
    registry.tool(
        "analyze_history",
        effects="read",
        description=(
            "Compare keyword counts in prior messages in the current conversation. "
            "Omit query to inspect up to 16 informative terms from this Run's input "
            "messages, or supply a focused query. Group counts, recent and previous "
            "seven-day counts, speaker distribution and unambiguous current-sender "
            "counts remain separate. Current Run inputs are excluded; complete "
            "reports whether indexed history is caught up."
        ),
    )(bind(_analyze_history, retrieval=retrieval))
    registry.tool(
        "read_history",
        effects="read",
        description=(
            "Read a bounded range from a cited message in this conversation. "
            "Continue with start and length; the source is revalidated through "
            "Messaging and cannot cross the current conversation."
        ),
    )(_read_history)
    registry.tool(
        "trace_thread",
        effects="read",
        description=(
            "Trace up to max_depth explicit reply ancestors from a cited message. "
            "The result is chronological and marks recalled, cleared, missing, "
            "ambiguous or unsupported links without inventing a parent."
        ),
    )(_trace_thread)
    registry.tool(
        "inspect_member",
        effects="read",
        description=(
            "Search the current group's available native member directory by card, "
            "nickname or physical ID. Returns only matching current members; "
            "unavailable member data is reported as incomplete rather than "
            "treated as no match."
        ),
    )(_inspect_member)
