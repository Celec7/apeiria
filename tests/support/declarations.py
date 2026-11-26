"""Reset process-local public tool declarations between tests."""

from apeiria.harness.tools import declarations as module


def clear(owner: str | None = None) -> None:
    """Clear all declarations or one owner without a production test hook."""
    if owner is None:
        module._DECLARATIONS.clear()
    else:
        module._DECLARATIONS.pop(owner, None)
