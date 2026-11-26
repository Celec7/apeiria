"""Validate web search and reader providers without opening network resources."""

from typing import Literal

from pydantic import Field, model_validator

from apeiria.webtools.types import Value

ProviderName = Literal["deepseek", "tavily", "exa", "jina"]


class Provider(Value):
    """Select one immutable credential version for a known web provider."""

    enabled: bool = True
    credential: str | None = Field(default=None, min_length=1, max_length=128)


class Settings(Value):
    """Control independent web search and reading provider selections."""

    enabled: bool = False
    search_provider: Literal["deepseek", "tavily", "exa"] | None = None
    reader_provider: ProviderName | None = None
    providers: dict[ProviderName, Provider] = Field(default_factory=dict)

    @model_validator(mode="after")
    def selected_providers_are_ready(self) -> Settings:
        """Require enabled provider records and credentials for selected actions."""
        if not self.enabled:
            return self
        for action, selected in (
            ("搜索", self.search_provider),
            ("网页阅读", self.reader_provider),
        ):
            if selected is None:
                raise ValueError(f"启用网页能力前必须选择{action}后端")
            provider = self.providers.get(selected)
            if provider is None or not provider.enabled:
                reason = f"{action}后端必须在 providers 中启用"
                raise ValueError(reason)
            if provider.credential is None and not (
                selected == "jina" and action == "网页阅读"
            ):
                raise ValueError(f"{action}后端必须配置凭据")
        return self
