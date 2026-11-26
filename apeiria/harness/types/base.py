"""Provide the immutable pydantic base for Harness boundary values."""

from pydantic import BaseModel, ConfigDict


class Value(BaseModel):
    """Keep Harness boundary values independent from live database records."""

    model_config = ConfigDict(frozen=True, extra="forbid")
