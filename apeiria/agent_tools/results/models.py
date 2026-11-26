"""Describe retained tool-result read and search arguments."""

from pydantic import Field

from apeiria.harness.types import Value


class ReadToolResult(Value):
    """Read one bounded character range from a result produced in this Run."""

    reference: str = Field(pattern=r"^[0-9a-f]{64}$")
    start: int = Field(default=0, ge=0)
    length: int = Field(default=2048, ge=1, le=4096)


class SearchToolResult(Value):
    """Search one retained result without rerunning its originating tool."""

    reference: str = Field(pattern=r"^[0-9a-f]{64}$")
    query: str = Field(min_length=1, max_length=256)
    start: int = Field(default=0, ge=0)
    around: int = Field(default=80, ge=0, le=512)
