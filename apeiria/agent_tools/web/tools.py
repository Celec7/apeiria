"""Register provider-backed web search and Run-scoped page reading tools."""

from apeiria.harness.tools.authoring import (
    Err,
    Ok,
    ToolContext,
    ToolFailure,
    ToolRegistry,
    ToolResult,
    bind,
)
from apeiria.harness.tools.ports import ContentPort
from apeiria.webtools import Page, SearchResult, WebError
from apeiria.webtools.service import WebTools

from .models import WebPageRead, WebRead, WebSearch

ERROR_MESSAGES = {
    "all_queries_failed": "所有查询均未成功，请检查服务状态或凭据后重试。",
    "authentication_or_policy_error": "网页服务拒绝了本次请求，请检查凭据或服务策略。",
    "account_or_credit_error": "网页服务账户额度不足。",
    "credential_unavailable": "网页服务凭据不可用，请重新设置。",
    "invalid_arguments": "查询条件无效或超出限制。",
    "invalid_response": "网页服务返回了无法识别的结果。",
    "invalid_url": "仅支持公开的 HTTP(S) 网页地址。",
    "network_error": "网页服务暂时无法连接。",
    "page_unavailable": "网页服务无法读取该页面。",
    "provider_unavailable": "网页服务配置不可用。",
    "rate_limited": "网页服务请求过于频繁，请稍后重试。",
    "request_rejected": "网页服务拒绝了本次请求。",
    "response_too_large": "网页服务返回内容超过限制。",
    "service_unavailable": "网页服务当前未启动。",
    "timeout": "网页请求超时。",
    "upstream_error": "网页服务暂时发生错误。",
    "empty_page": "网页服务没有提取到可读内容。",
}


async def _search(
    arguments: WebSearch, context: ToolContext, service: WebTools
) -> ToolResult[SearchResult]:
    """Search within this Run's deadline and cancellation scope."""
    context.check()
    try:
        result = await service.search(
            arguments.queries,
            limit=arguments.limit,
            deadline=context.deadline,
            cancelled=context.cancelled,
        )
    except WebError as exc:
        return Err(
            ToolFailure(
                code=exc.code,
                message=ERROR_MESSAGES.get(exc.code, "网页操作未能完成。"),
            )
        )
    if result.missing_queries:
        all_failed = len(result.missing_queries) == len(result.queries)
        return Err(
            ToolFailure(
                code=("all_queries_failed" if all_failed else "queries_incomplete"),
                message=(
                    ERROR_MESSAGES["all_queries_failed"]
                    if all_failed
                    else "部分查询失败，已有结果仍可使用。"
                ),
                material=result,
            )
        )
    return Ok(result)


async def _read(
    arguments: WebRead,
    context: ToolContext,
    service: WebTools,
    content: ContentPort,
) -> ToolResult[WebPageRead]:
    """Fetch once or read an offset from a page retained by the current Run."""
    context.check()
    try:
        if arguments.url is not None:
            page = await service.read(
                arguments.url,
                deadline=context.deadline,
                cancelled=context.cancelled,
            )
            context.check()
            reference = await content.store_tool_material(
                context.run_id, "web.page", page.model_dump(mode="json")
            )
            start = 0
        else:
            value = await content.read_tool_material(
                context.run_id, arguments.reference or "", "web.page"
            )
            if value is None:
                return Err(
                    ToolFailure(
                        code="reference_expired",
                        message="网页材料已过期或不属于当前执行。",
                    )
                )
            page = Page.model_validate(value)
            reference = arguments.reference or ""
            start = arguments.offset or 0
        end = min(len(page.content), start + arguments.length)
        if start > len(page.content):
            return Err(
                ToolFailure(code="invalid_offset", message="读取位置超出网页内容范围。")
            )
        return Ok(
            WebPageRead(
                reference=reference,
                url=page.url,
                final_url=page.final_url,
                title=page.title,
                locally_truncated=page.locally_truncated,
                text=page.content[start:end],
                start=start,
                next_offset=end if end < len(page.content) else None,
                total_characters=len(page.content),
            )
        )
    except WebError as exc:
        return Err(
            ToolFailure(
                code=exc.code,
                message=ERROR_MESSAGES.get(exc.code, "网页操作未能完成。"),
            )
        )


def register(registry: ToolRegistry, service: WebTools, content: ContentPort) -> None:
    """Declare optional web capabilities behind their provider owner."""
    registry.tool(
        "web_search",
        effects="read",
        description=(
            "Search up to eight concise web queries. Returns independent query "
            "outcomes, citations, and partial failures; empty success means no matches."
        ),
    )(bind(_search, service=service))
    registry.tool(
        "web_read",
        effects="read",
        description=(
            "Read a public web page once, then continue with its reference and offset. "
            "The reference belongs to this Run and does not fetch the URL again. "
            "For installed command help, use plugin_help's homepage as the URL."
        ),
    )(bind(_read, service=service, content=content))
