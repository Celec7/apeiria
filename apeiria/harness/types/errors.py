"""Reject invalid facts, claims and transitions before dependent work advances."""


class HarnessError(ValueError):
    """Reject invalid facts, claims or transitions before dependent work advances."""


class ExecutionError(HarnessError):
    """Stop a turn with a safe category independent of supplier or platform bodies."""

    def __init__(self, code: str, message: str) -> None:
        """Retain the category without exposing source text in diagnostics."""
        super().__init__(message)
        self.code = code


class AttentionConflictError(HarnessError):
    """Reject a stale configuration revision rather than overwrite another edit."""


class PreparationChangedError(HarnessError):
    """Invalidate an unclaimed preparation whose definition or context has changed."""


class _ContextSourcesChangedError(PreparationChangedError):
    """Reject a context replacement built from messages that are no longer valid."""


class PersonaChangedError(PreparationChangedError):
    """Reject participation prepared under instructions that are no longer current."""
