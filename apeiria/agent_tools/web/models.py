"""Describe web search and page-read arguments and results."""

from pydantic import Field, model_validator

from apeiria.harness.types import Value

MAX_PAGE_SLICE = 4096


class WebSearch(Value):
    """Describe bounded queries and the per-query result count."""

    queries: tuple[str, ...] = Field(min_length=1, max_length=8)
    limit: int = Field(default=5, ge=1, le=10)


class WebRead(Value):
    """Select one URL fetch or a continuation from this Run's page material."""

    url: str | None = Field(default=None, min_length=1, max_length=8192)
    reference: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    offset: int | None = Field(default=None, ge=0)
    length: int = Field(default=MAX_PAGE_SLICE, ge=1, le=MAX_PAGE_SLICE)

    @model_validator(mode="after")
    def select_one_source(self) -> WebRead:
        """Require URL-only initial reads or reference-only continuation reads."""
        if (self.url is None) == (self.reference is None):
            reason = "必须且只能选择 url 或 reference"
            raise ValueError(reason)
        if self.url is not None and self.offset is not None:
            reason = "首次读取不能指定 offset"
            raise ValueError(reason)
        if self.reference is not None and self.offset is None:
            reason = "继续读取必须指定 offset"
            raise ValueError(reason)
        return self


class WebPageRead(Value):
    """Return one bounded range from a fetched or retained web page."""

    reference: str = Field(pattern=r"^[0-9a-f]{64}$")
    url: str
    final_url: str | None
    title: str
    locally_truncated: bool
    text: str
    start: int = Field(ge=0)
    next_offset: int | None = Field(default=None, ge=0)
    total_characters: int = Field(ge=0)
