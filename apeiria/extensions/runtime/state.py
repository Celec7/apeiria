"""Project current-process native observations without importing or mutating them."""

from collections.abc import Mapping
from typing import Literal

from apeiria.extensions.runtime.runtime import current as current_runtime
from apeiria.extensions.types import RuntimeEntry, RuntimeFailure, RuntimeState

__all__ = ["runtime_state"]


def runtime_state(
    kinds: Mapping[str, Literal["plugin", "adapter"]] | None = None,
) -> RuntimeState:
    """Read current-process observations without importing or changing modules.

    Args:
        kinds: Optional configured module-to-kind mapping.
    """
    runtime = current_runtime()
    if runtime is None:
        return RuntimeState(active=False)
    mapping = kinds or {}
    entries = []
    for module in sorted(runtime.observed_modules()):
        observation = runtime.snapshot(
            module, loaded=runtime.states.get(module) == "loaded"
        )
        failure = (
            RuntimeFailure(
                kind=observation.failure.kind,
                module=observation.failure.module,
                error_type=observation.failure.error_type,
            )
            if observation.failure is not None
            else None
        )
        entries.append(
            RuntimeEntry(
                kind=mapping.get(module),
                module=module,
                state=observation.state,
                failure=failure,
                dependencies=tuple(
                    dependency.module for dependency in observation.dependencies
                ),
            )
        )
    return RuntimeState(active=True, entries=tuple(entries))
