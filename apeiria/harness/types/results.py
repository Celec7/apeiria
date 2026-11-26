"""Separate a typed business report from Harness execution and effect records."""

from dataclasses import dataclass

MAX_CODE_LENGTH = 64
MAX_MESSAGE_LENGTH = 512


@dataclass(frozen=True, slots=True)
class Ok[T]:
    """Report that a tool reached its declared business completion condition."""

    value: T


@dataclass(frozen=True, slots=True)
class Err[E]:
    """Report an expected business failure instead of raising a framework error."""

    error: E


type Result[T, E] = Ok[T] | Err[E]


@dataclass(frozen=True, slots=True)
class ToolFailure[T]:
    """Describe one business failure and optional material of the success type."""

    code: str
    message: str
    material: T | None = None

    def __post_init__(self) -> None:
        """Reject malformed stable codes and unbounded model-visible messages."""
        if not isinstance(self.code, str) or not (
            1 <= len(self.code) <= MAX_CODE_LENGTH
        ):
            reason = "工具失败码必须是 1 到 64 个字符的字符串"
            raise ValueError(reason)
        if not isinstance(self.message, str) or not (
            1 <= len(self.message) <= MAX_MESSAGE_LENGTH
        ):
            reason = "工具失败说明必须是 1 到 512 个字符的字符串"
            raise ValueError(reason)


type ToolResult[T] = Result[T, ToolFailure[T]]
