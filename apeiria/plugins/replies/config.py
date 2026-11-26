"""Validate concise standalone trigger and reply rule documents."""

import re
from functools import cached_property
from string import Formatter
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONTEXT_FIELDS = frozenset(
    {
        "platform",
        "bot_id",
        "user_id",
        "user_name",
        "group_id",
        "group_name",
        "scene",
        "scene_id",
        "parent_id",
        "channel_id",
        "text",
        "date",
        "time",
        "trigger",
    }
)


def _fields(text: str) -> set[str]:
    """Allow flat placeholders and escaped braces without expressions."""
    result = set()
    for _, name, spec, conversion in Formatter().parse(text):
        if name is not None:
            if not name.isidentifier() or spec or conversion:
                message = "模板仅支持 {变量名} 和双大括号转义"
                raise ValueError(message)
            result.add(name)
    return result


class Match(BaseModel):
    """Keep a comparison mode and its alternative patterns together."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["full", "contains", "start", "end", "regex"]
    patterns: tuple[str, ...] = Field(min_length=1)
    ignore_case: bool = True
    strip: bool = True

    @cached_property
    def expressions(self) -> tuple[re.Pattern[str], ...]:
        """Compile all expressions using the configured case policy."""
        return tuple(
            re.compile(
                value.strip() if self.strip else value,
                re.IGNORECASE if self.ignore_case else 0,
            )
            for value in self.patterns
        )

    @model_validator(mode="after")
    def valid(self) -> Match:
        """Reject blank patterns and malformed expressions at load time."""
        if any(
            not value or (self.strip and not value.strip()) for value in self.patterns
        ):
            raise ValueError("匹配内容不能为空")
        if self.kind == "regex":
            try:
                _ = self.expressions
            except re.error as exc:
                raise ValueError("正则表达式无效") from exc
        return self


class Reply(BaseModel):
    """Describe one optional text and local image with relative weight."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str | None = Field(default=None, min_length=1, max_length=65536)
    image: str | None = Field(default=None, min_length=1, max_length=1024)
    weight: float = Field(default=1, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid(self) -> Reply:
        """Require content and validate every text placeholder."""
        if self.text is None and self.image is None:
            raise ValueError("回复需要文字或图片")
        if self.text is not None:
            _fields(self.text)
        return self


class Rule(BaseModel):
    """Define one ordered match, scope and weighted reply policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    match: Match
    reply: tuple[Reply, ...] = Field(min_length=1)
    scenes: set[Literal["group", "private", "channel"]] = Field(default_factory=set)
    groups: set[str] = Field(default_factory=set)
    exclude_groups: set[str] = Field(default_factory=set)
    users: set[str] = Field(default_factory=set)
    exclude_users: set[str] = Field(default_factory=set)
    to_me: bool = False
    chance: float = Field(default=1, ge=0, le=1)
    block: bool = True
    enabled: bool = True
    source: str = Field(default="", exclude=True)

    @field_validator("match", mode="before")
    @classmethod
    def parse_match(cls, value: Any) -> dict[str, Any]:
        """Accept a literal or one named matching mode with optional modifiers."""
        if isinstance(value, str):
            return {"kind": "full", "patterns": [value]}
        if not isinstance(value, dict):
            message = "match 需要文字或匹配配置"
            raise ValueError(message)  # noqa: TRY004 - Pydantic accepts value errors.
        modes = {"full", "contains", "start", "end", "regex"}
        chosen = modes.intersection(value)
        if len(chosen) != 1 or set(value) - modes - {"ignore_case", "strip"}:
            message = "match 需要且只能指定一种匹配方式"
            raise ValueError(message)
        name = chosen.pop()
        patterns = value[name]
        return {
            "kind": name,
            "patterns": [patterns] if isinstance(patterns, str) else patterns,
            **{key: value[key] for key in ("ignore_case", "strip") if key in value},
        }

    @field_validator("reply", mode="before")
    @classmethod
    def parse_reply(cls, value: Any) -> list[Any]:
        """Normalize a single reply or list of text and weighted content."""
        values = value if isinstance(value, list) else [value]
        return [{"text": item} if isinstance(item, str) else item for item in values]

    @model_validator(mode="after")
    def validate_variables(self) -> Rule:
        """Require each template capture to exist in every matching alternative."""
        captures = (
            [set(expr.groupindex) for expr in self.match.expressions]
            if self.match.kind == "regex"
            else [set()]
        )
        if any(item & CONTEXT_FIELDS for item in captures):
            raise ValueError("正则捕获不能覆盖内置变量")
        for item in self.reply:
            if item.text is not None and any(
                _fields(item.text) - CONTEXT_FIELDS - names for names in captures
            ):
                raise ValueError("回复模板包含匹配条件未提供的变量")
        return self


class Rules(BaseModel):
    """Validate one ordered external YAML document."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    rules: tuple[Rule, ...] = ()


class Options(BaseModel):
    """Set native matcher priorities for the independent replies plugin."""

    priority: int = 12
    """Priority of rule matching; lower values run earlier after restart."""
    command_priority: int = 5
    """Priority of the superuser reload command; applied after restart."""


class Config(BaseModel):
    """Expose matcher configuration while rules remain in LocalStore."""

    replies: Options = Field(default_factory=Options)
    """Native response priorities; rule content remains in the rules directory."""
