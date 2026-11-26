"""Define the small streaming boundary shared by supplier protocols."""

from collections.abc import AsyncGenerator
from typing import Protocol

from apeiria.models.types import GenerationDelta, GenerationRequest, GenerationResult


class Client(Protocol):
    """Describe a lazy supplier client without exposing SDK objects."""

    async def close(self) -> None:
        """Release transport resources owned by this client."""

    def stream(
        self, request: GenerationRequest, model: str, call_id: str
    ) -> AsyncGenerator[GenerationDelta | GenerationResult]:
        """Stream normalized fragments and one complete result."""
