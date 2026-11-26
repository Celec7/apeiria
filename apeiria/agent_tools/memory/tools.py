"""Register the memory capability through its public owner boundary."""

from pydantic import ValidationError

from apeiria.harness.tools.authoring import (
    Err,
    Ok,
    ToolContext,
    ToolFailure,
    ToolObservation,
    ToolRegistry,
    ToolResult,
    bind,
)
from apeiria.memory import (
    MemoryEraseReceipt,
    MemoryItem,
    MemoryOperationError,
    MemoryPack,
    MemoryWriteIntent,
    MemoryWriteReceipt,
)
from apeiria.memory.service import Memories
from apeiria.messaging import MessageRef

from .models import EraseMemory, ReadMemory, SearchMemory, WriteMemory


def _sources(context: ToolContext) -> tuple[MessageRef, ...]:
    """Return exact current Run sources in stable first-seen order."""
    return tuple(dict.fromkeys((*context.inputs, *context.background)))


async def _search(
    arguments: SearchMemory, context: ToolContext, memories: Memories
) -> ToolResult[MemoryPack]:
    """Return one bounded pack without writing memory state."""
    context.check()
    try:
        result = await memories.search(
            arguments.query,
            inputs=context.inputs,
            background=context.background,
            channel_id=context.channel.id,
            include_historical=arguments.include_historical,
            include_archived=arguments.include_archived,
            limit=arguments.limit,
        )
    except MemoryOperationError as exc:
        return _failed("memory_unavailable", str(exc))
    return Ok(result)


async def _read(
    arguments: ReadMemory, context: ToolContext, memories: Memories
) -> ToolResult[MemoryItem]:
    """Read one visible memory without disclosing out-of-scope existence."""
    context.check()
    try:
        value = await memories.read(
            arguments.identity,
            inputs=context.inputs,
            background=context.background,
            channel_id=context.channel.id,
        )
    except MemoryOperationError as exc:
        return _failed("memory_unavailable", str(exc))
    if value is None:
        return _not_found()
    return Ok(value)


async def _write(
    arguments: WriteMemory, context: ToolContext, memories: Memories
) -> ToolResult[MemoryWriteReceipt]:
    """Submit one proposal and return the program's synchronized disposition."""
    context.check()
    try:
        intent = MemoryWriteIntent.model_validate(arguments.model_dump())
    except ValidationError as exc:
        return Ok(
            MemoryWriteReceipt(
                status="rejected_invalid",
                reason=_validation_reason(exc),
            )
        )
    result = await memories.write(
        intent,
        inputs=_sources(context),
        channel_id=context.channel.id,
        run_id=context.run_id,
    )
    if result.status == "committed" and result.memory_id is not None:
        context.observations.effect(
            ToolObservation(
                kind=f"memory.{intent.intent}",
                data={"identity": result.memory_id},
            )
        )
    return Ok(result)


async def _erase(
    arguments: EraseMemory, context: ToolContext, memories: Memories
) -> ToolResult[MemoryEraseReceipt]:
    """Request erasure; the owner checks the current human request independently."""
    context.check()
    result = await memories.erase(
        arguments.identity,
        inputs=context.inputs,
        background=context.background,
        channel_id=context.channel.id,
        run_id=context.run_id,
        reason=arguments.reason,
    )
    if result.status == "erased":
        context.observations.effect(
            ToolObservation(
                kind="memory.erased",
                data={"identity": arguments.identity},
            )
        )
    return Ok(result)


def _not_found[T]() -> ToolResult[T]:
    """Avoid distinguishing missing from out-of-scope memories."""
    return Err(ToolFailure(code="memory_unavailable", message="当前范围内没有此记忆"))


def _failed[T](code: str, message: str) -> ToolResult[T]:
    """Report a known unavailable operation without claiming a memory effect."""
    return Err(ToolFailure(code=code, message=message[:512]))


def _validation_reason(error: ValidationError) -> str:
    """Render only the model-facing validation message, never the input body."""
    return error.errors()[0].get("msg", "记忆提议结构无效")[:512]


def register(registry: ToolRegistry, memories: Memories) -> None:
    """Declare the four memory tools without starting a background lifecycle."""
    registry.tool(
        "memory_search",
        effects="read",
        description=(
            "Search visible memories by text. Historical and archived items are "
            "excluded unless requested. A no_hit result is not proof that no "
            "memory exists when degraded is non-empty."
        ),
    )(bind(_search, memories=memories))
    registry.tool(
        "memory_read",
        effects="read",
        description=(
            "Read one cited memory identity before superseding or erasing it. "
            "A missing result does not disclose whether it exists outside scope."
        ),
    )(bind(_read, memories=memories))
    registry.tool(
        "memory_write",
        effects="action",
        description=(
            "Submit a memory intent: create, supersede, retract or archive. Cite "
            "message references from this Run as evidence; the program derives "
            "the subject from those speakers. Audiences are conversation, groups "
            "or private. The receipt reports validation and duplicate conflicts."
        ),
    )(bind(_write, memories=memories))
    registry.tool(
        "memory_erase",
        effects="action",
        description=(
            "Request permanent erasure only when a current human explicitly asks "
            "for it. The program verifies the requesting speaker and group "
            "responsibility; this is not a value judgment."
        ),
    )(bind(_erase, memories=memories))
