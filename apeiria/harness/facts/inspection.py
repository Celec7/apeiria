"""Expose bounded read-only execution inspection to management consumers."""

from typing import Literal

from apeiria.harness.facts.content import ContentReads
from apeiria.harness.facts.observations import (
    DailyObservation,
    DailyObservationFilters,
    Observations,
    ReplyFailure,
    RunObservation,
)
from apeiria.harness.facts.run_material_view import (
    MAX_RUN_MATERIAL_CHUNK,
    RunMaterialChunk,
)
from apeiria.harness.facts.run_trace import RunTracePage
from apeiria.harness.ports import AgentInspection

__all__ = ["RunInspection"]


class RunInspection(AgentInspection):
    """Join retained summaries, timelines and materials without control access."""

    def __init__(self, observations: Observations, content: ContentReads) -> None:
        """Bind read owners; construction creates no clients or background work."""
        self._observations = observations
        self._content = content

    async def runs(
        self,
        *,
        channel_id: int | None = None,
        before: tuple[int, str] | None = None,
        limit: int = 50,
    ) -> tuple[RunObservation, ...]:
        """Read a finite page of unexpired run summaries."""
        return await self._observations.runs(
            channel_id=channel_id, before=before, limit=limit
        )

    async def reply_failures(
        self, channel_id: int, message_ids: tuple[int, ...]
    ) -> tuple[ReplyFailure, ...]:
        """Read confirmed failures linked to the requested current input page."""
        return await self._observations.reply_failures(channel_id, message_ids)

    async def daily(
        self, filters: DailyObservationFilters
    ) -> tuple[DailyObservation, ...]:
        """Read a finite, identity-free aggregate page."""
        return await self._observations.daily(filters)

    async def run_summary(self, run_id: str) -> RunObservation | None:
        """Read one exact retained summary."""
        return await self._observations.get(run_id)

    async def trace(
        self, run_id: str, *, after: int = 0, limit: int = 100
    ) -> RunTracePage:
        """Read a bounded timeline projection for one exact run."""
        return await self._content.trace(run_id, after=after, limit=limit)

    async def model_material(
        self,
        run_id: str,
        step_id: str,
        part: Literal["input", "parameters", "output"],
        *,
        offset: int = 0,
        length: int = MAX_RUN_MATERIAL_CHUNK,
    ) -> RunMaterialChunk:
        """Read one model request or response part under its run ownership."""
        return await self._content.read_model_material(
            run_id, step_id, part, offset=offset, length=length
        )

    async def tool_call_material(
        self,
        run_id: str,
        step_id: str,
        call_id: str,
        part: Literal["review", "arguments", "execution", "result"],
        *,
        offset: int = 0,
        length: int = MAX_RUN_MATERIAL_CHUNK,
    ) -> RunMaterialChunk:
        """Read one tool-call material without replaying the handler."""
        return await self._content.read_tool_call_material(
            run_id, step_id, call_id, part, offset=offset, length=length
        )
