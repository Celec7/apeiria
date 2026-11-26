"""Own the Harness-only turn-ending control."""

from apeiria.harness.tools.authoring import ToolContext
from apeiria.harness.tools.context import finish_port
from apeiria.harness.tools.definitions import Tools
from apeiria.harness.types import ToolOutput, Value


class EndTurn(Value):
    """End the current turn without requiring any visible response."""


async def _end(_arguments: EndTurn, context: ToolContext) -> ToolOutput:
    """End only after background work and model result delivery have settled."""
    return await finish_port(context).check()


def register(tools: Tools) -> None:
    """Declare the reserved finish control outside the ordinary tool author API."""
    tools.register_control(
        "apeiria",
        "end_turn",
        parameters=EndTurn,
        handler=_end,
        description=(
            "End this turn after any desired actions, or remain silent. "
            "Must be the final call in a batch. Running background tasks must be "
            "waited for or cancelled, and completed results must be received first. "
            "It does not undo or confirm other effects."
        ),
    )
