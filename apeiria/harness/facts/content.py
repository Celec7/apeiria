"""Read trace and material projections under the owning Records gate."""

import re
from typing import TYPE_CHECKING, Literal

from sqlalchemy.exc import SQLAlchemyError

from apeiria.harness.facts.material_reads import (
    read_model_material,
    read_tool_call_material,
)
from apeiria.harness.facts.materials import Materials, put
from apeiria.harness.facts.run_material_view import (
    MAX_RUN_MATERIAL_CHUNK,
    RunMaterialChunk,
)
from apeiria.harness.facts.run_trace import RunTracePage
from apeiria.harness.facts.run_trace import trace as read_trace
from apeiria.harness.types import (
    HarnessError,
    ReviewReport,
    ToolRecordError,
    ToolResultMatch,
    ToolResultSearch,
    ToolResultSlice,
)

MAX_TOOL_RESULT_SLICE = 4 * 1024
MAX_TOOL_RESULT_MATCHES = 4
MAX_TOOL_RESULT_QUERY = 256
MAX_TOOL_RESULT_AROUND = 512

if TYPE_CHECKING:
    from pydantic import JsonValue

    from apeiria.db import DbWriteGate
    from apeiria.harness.facts.eventlog import Events


class ContentReads:
    """Read trace and material projections under the owning fact gate."""

    def __init__(
        self,
        gate: DbWriteGate,
        events: Events,
        materials: Materials,
    ) -> None:
        """Bind the existing read owners without opening queues or clients."""
        self._gate = gate
        self.events = events
        self.materials = materials

    async def trace(
        self, run_id: str, *, after: int = 0, limit: int = 100
    ) -> RunTracePage:
        """Read a bounded owner-safe timeline projection for one exact run."""
        return await read_trace(self.events, run_id, after=after, limit=limit)

    async def read_model_material(
        self,
        run_id: str,
        step_id: str,
        part: Literal["input", "parameters", "output"],
        *,
        offset: int = 0,
        length: int = MAX_RUN_MATERIAL_CHUNK,
    ) -> RunMaterialChunk:
        """Read a requested model part under its exact step and run ownership."""
        return await read_model_material(
            self.events,
            self.materials,
            run_id,
            step_id,
            part,
            offset=offset,
            length=length,
        )

    async def read_tool_call_material(
        self,
        run_id: str,
        step_id: str,
        call_id: str,
        part: Literal["review", "arguments", "execution", "result"],
        *,
        offset: int = 0,
        length: int = MAX_RUN_MATERIAL_CHUNK,
    ) -> RunMaterialChunk:
        """Read one exact tool-call material without replaying the handler."""
        return await read_tool_call_material(
            self.events,
            self.materials,
            run_id,
            step_id,
            call_id,
            part,
            offset=offset,
            length=length,
        )

    async def review(self, run_id: str, reference: str) -> ReviewReport | None:
        """Read retained review material under the current run's ownership hold.

        Missing or expired material returns None. Other material types are
        rejected; the reference alone does not grant another run access.
        """
        material = await self.materials.get(run_id, reference)
        if material is None:
            return None
        if material.format != "tool.review":
            reason = "执行材料不是工具审查记录"
            raise HarnessError(reason)
        return ReviewReport.model_validate(material.value)

    async def read_tool_result(
        self, run_id: str, reference: str, *, start: int = 0, length: int = 2048
    ) -> ToolResultSlice | None:
        """Read a bounded character range under the owning run's retention hold."""
        if re.fullmatch(r"[0-9a-f]{64}", reference) is None:
            raise HarnessError("工具结果引用无效")
        if start < 0 or not 1 <= length <= MAX_TOOL_RESULT_SLICE:
            raise HarnessError("工具结果读取范围超出限制")
        material = await self.materials.get(run_id, reference)
        content = material.value.get("content") if material is not None else None
        if material is None:
            return None
        if material.format != "tool.result" or not isinstance(content, str):
            raise HarnessError("引用不是可读取的工具结果")
        end = min(len(content), start + length)
        return ToolResultSlice(
            text=content[start:end],
            start=start,
            next=end if end < len(content) else None,
            total=len(content),
        )

    async def store_tool_material(
        self, run_id: str, format_: str, value: dict[str, JsonValue]
    ) -> str:
        """Store bounded tool-owned content with a hold scoped to this Run.

        Only registered material formats are accepted. The returned opaque
        reference is useful only while the owning Run retains its hold.
        """
        if format_ != "web.page" or not re.fullmatch(r"[0-9a-f]{32}", run_id):
            reason = "工具材料类型或 Run 标识无效"
            raise HarnessError(reason)
        try:
            async with self._gate.write() as session:
                return await put(session, run_id, format_, value)
        except (SQLAlchemyError, HarnessError) as exc:
            raise ToolRecordError(run_id) from exc

    async def read_tool_material(
        self, run_id: str, reference: str, format_: str
    ) -> dict[str, JsonValue] | None:
        """Read detached tool material through the owning Run's current hold."""
        if (
            format_ != "web.page"
            or not re.fullmatch(r"[0-9a-f]{32}", run_id)
            or re.fullmatch(r"[0-9a-f]{64}", reference) is None
        ):
            raise HarnessError("工具材料引用无效")
        material = await self.materials.get(run_id, reference)
        if material is None:
            return None
        if material.format != format_:
            raise HarnessError("工具材料类型不匹配")
        return material.value

    async def search_tool_result(
        self,
        run_id: str,
        reference: str,
        query: str,
        *,
        start: int = 0,
        around: int = 80,
    ) -> ToolResultSearch | None:
        """Find bounded exact-text matches without rerunning a tool."""
        if re.fullmatch(r"[0-9a-f]{64}", reference) is None:
            raise HarnessError("工具结果引用无效")
        if (
            start < 0
            or not query
            or len(query) > MAX_TOOL_RESULT_QUERY
            or not 0 <= around <= MAX_TOOL_RESULT_AROUND
        ):
            raise HarnessError("工具结果搜索条件超出限制")
        material = await self.materials.get(run_id, reference)
        content = material.value.get("content") if material is not None else None
        if material is None:
            return None
        if material.format != "tool.result" or not isinstance(content, str):
            raise HarnessError("引用不是可搜索的工具结果")
        matches: list[ToolResultMatch] = []
        position = start
        next_position = None
        while len(matches) < MAX_TOOL_RESULT_MATCHES:
            found = content.find(query, position)
            if found < 0:
                break
            excerpt_start = max(0, found - around)
            end = min(len(content), found + len(query) + around)
            matches.append(
                ToolResultMatch(
                    start=excerpt_start, end=end, text=content[excerpt_start:end]
                )
            )
            position = found + len(query)
        else:
            found = content.find(query, position)
            if found >= 0:
                next_position = found
        return ToolResultSearch(matches=tuple(matches), next=next_position)
