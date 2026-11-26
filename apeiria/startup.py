"""Order application installation steps by their explicit dependencies."""

from collections.abc import Callable, Sequence
from graphlib import CycleError, TopologicalSorter

from nonebot.log import logger


class Plan:
    """Validate an installation graph before running any step serially.

    This plan orders synchronous application setup. NoneBot retains ownership
    of plugin loading and runtime startup/shutdown hooks.
    """

    def __init__(self) -> None:
        """Create an empty graph of named steps and their prerequisites."""
        self._steps: dict[str, tuple[Callable[[], None], tuple[str, ...]]] = {}

    def add(
        self,
        name: str,
        action: Callable[[], None],
        *,
        depends: Sequence[str] = (),
    ) -> None:
        """Declare one action and the names that must complete before it.

        Args:
            name: Unique step name used in dependencies and diagnostics.
            action: Synchronous installation action.
            depends: Names of prerequisite steps, including forward references.
        """
        if name in self._steps:
            message = f"duplicate startup step: {name}"
            raise ValueError(message)
        self._steps[name] = (action, tuple(depends))

    def run(self) -> None:
        """Validate the complete graph and stop at the first action failure.

        Raises:
            ValueError: The graph contains unknown, duplicate or cyclic edges.
            Exception: An action failed; its original exception is preserved.
        """
        order = self._order()
        for name in order:
            action, _ = self._steps[name]
            logger.debug("Startup step: {}", name)
            try:
                action()
            except Exception as exc:
                exc.add_note(f"Apeiria startup step: {name}")
                logger.error("Startup stopped at step: {}", name)
                raise

    def _order(self) -> tuple[str, ...]:
        """Reject malformed graphs before producing a stable topological order."""
        graph = {name: depends for name, (_, depends) in self._steps.items()}
        for name, depends in graph.items():
            if len(depends) != len(set(depends)):
                message = f"duplicate startup dependency for: {name}"
                raise ValueError(message)
        unknown = {
            parent for edges in graph.values() for parent in edges
        } - graph.keys()
        if unknown:
            message = f"unknown startup dependency: {sorted(unknown)}"
            raise ValueError(message)
        try:
            return tuple(TopologicalSorter(graph).static_order())
        except CycleError as exc:
            message = f"startup dependency cycle: {exc.args[1]}"
            raise ValueError(message) from exc
