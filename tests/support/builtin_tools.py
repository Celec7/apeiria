"""Register the split built-in tools for focused Harness tests."""

from typing import TYPE_CHECKING

from apeiria.agent_tools import (
    conversation,
    history,
    memory,
    results,
    tasks,
    web,
)
from apeiria.harness.tools import Tools
from apeiria.harness.tools.control import register as register_control
from apeiria.harness.tools.registry import OwnerRegistry

if TYPE_CHECKING:
    from apeiria.harness.facts.content import ContentReads
    from apeiria.harness.tasks.agent import AgentTasks
    from apeiria.memory.service import Memories
    from apeiria.retrieval.index import Retrieval
    from apeiria.webtools.service import WebTools


def register(
    tools: Tools,
    content: ContentReads | None = None,
    retrieval: Retrieval | None = None,
    memories: Memories | None = None,
    webtools: WebTools | None = None,
    agent_tasks: AgentTasks | None = None,
) -> None:
    """Install the same split built-ins used by application assembly."""
    registry = OwnerRegistry(tools, "apeiria")
    background_registry = OwnerRegistry(tools, "apeiria.background")
    register_control(tools)
    conversation.register(registry)
    if content is not None:
        results.register(registry, content)
    if retrieval is not None:
        history.register(registry, retrieval)
    if memories is not None:
        memory.register(registry, memories)
    if webtools is not None and content is not None:
        web.register(registry, webtools, content)
    tasks.register(registry, background_registry, agent_tasks)


__all__ = ["register"]
