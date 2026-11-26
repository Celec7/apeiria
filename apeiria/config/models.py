"""Define the application configuration document and its typed values."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from apeiria.app_dependencies import protects_application_dependency
from apeiria.extension_entries import entry_index, parse_groups
from apeiria.harness import Settings as HarnessSettings
from apeiria.models import ModelSettings
from apeiria.webtools.config import Settings as WebToolsSettings

GROUPED_FORMAT = 2
MAX_SOURCE_SIZE = 1024 * 1024
MAX_VALUE_COUNT = 100000
MAX_VALUE_DEPTH = 64


class ConfigError(ValueError):
    """Report an absent, invalid, or concurrently changed configuration."""


class ConfigConflictError(ConfigError):
    """Reject saving a draft based on different file contents."""


class Target(BaseModel):
    """Identify exactly one editable owner within the configuration document."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    section: Literal["nonebot", "plugins", "adapters", "apeiria"]
    module: str | None = Field(
        default=None,
        max_length=256,
        pattern=r"^[A-Za-z_][A-Za-z0-9_-]*(\.[A-Za-z_][A-Za-z0-9_-]*)*$",
    )

    @model_validator(mode="after")
    def module_scope(self) -> Target:
        """Require module identities only for native extension sections."""
        if (self.section in {"plugins", "adapters"}) != (self.module is not None):
            message = "插件和适配器必须指定模块，其他配置块不能指定模块"
            raise ValueError(message)
        return self


@dataclass(frozen=True)
class Issue:
    """Locate a validation failure without exposing submitted values or context."""

    target: Target
    path: tuple[str | int, ...]
    code: str


class ConfigValidationError(ConfigError):
    """Carry safe field locations alongside a human-readable validation error."""

    def __init__(self, message: str, issues: tuple[Issue, ...]) -> None:
        """Retain immutable issue projections without validator inputs or messages."""
        super().__init__(message)
        self.issues = issues


@dataclass(frozen=True)
class Source:
    """Pair editable source text with the revision of those exact bytes."""

    text: str
    revision: str


class UpdateSettings(BaseModel):
    """Configure optional GitHub download mirrors for stable release assets."""

    model_config = ConfigDict(extra="forbid")
    github_mirrors: tuple[str, ...] = ()
    """HTTPS prefixes used only for release-asset downloads, in order."""

    @field_validator("github_mirrors")
    @classmethod
    def mirror_prefixes(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Keep mirrors as simple HTTPS prefixes without credentials or queries."""
        result = []
        for value in values:
            parsed = urlsplit(value)
            if (
                parsed.scheme != "https"
                or not parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("GitHub 镜像必须是 HTTPS 前缀")  # noqa: TRY003
            result.append(value.rstrip("/"))
        return tuple(dict.fromkeys(result))


class AttachmentSettings(BaseModel):
    """Configure source-specific attachment content retention."""

    model_config = ConfigDict(extra="forbid")
    upload_ttl_days: int = Field(default=90, ge=0, le=3650)
    """Days after the latest message reference or content access to keep uploads."""
    cache_ttl_days: int = Field(default=30, ge=0, le=3650)
    """Days after the latest access to keep platform media cache content."""


class Settings(BaseModel):
    """Describe settings owned by the Apeiria application."""

    model_config = ConfigDict(extra="forbid")
    config_version: Literal[2] = GROUPED_FORMAT
    """Select the explicitly supported package-group format."""
    models: ModelSettings = Field(default_factory=ModelSettings)
    """Independent model service settings; disabled until explicitly enabled."""
    harness: HarnessSettings = Field(default_factory=HarnessSettings)
    """Independent IM agent settings; model calls remain separately controlled."""
    webtools: WebToolsSettings = Field(default_factory=WebToolsSettings)
    """Optional provider-backed web tools owned by the Harness."""
    attachments: AttachmentSettings = Field(default_factory=AttachmentSettings)
    """Source-specific attachment content retention."""
    database: Path = Path("data/apeiria.db")
    """SQLite database path relative to the application directory."""
    updates: UpdateSettings = Field(default_factory=UpdateSettings)
    """Optional GitHub download mirrors for stable release assets."""

    @field_validator("config_version", mode="before")
    @classmethod
    def integer_version(cls, value: Any) -> Any:
        """Keep booleans and floating-point values out of format selection."""
        if type(value) is not int:
            raise ValueError("配置格式版本必须是整数")
        return value

    @model_validator(mode="after")
    def agent_binding(self) -> Settings:
        """Require an enabled model binding without activating supplier resources."""
        if self.webtools.enabled and not self.harness.enabled:
            reason = "网页工具依赖已启用的 Harness"
            raise ValueError(reason)
        if not self.harness.enabled:
            return self
        bindings = (
            ("正式模型", self.harness.model),
            ("审查模型", self.harness.review_model),
            ("参与判断模型", self.harness.judgment_model),
            ("运行期监督模型", self.harness.watchdog_model),
        )
        if not self.models.enabled:
            reason = "Harness 的正式模型必须已配置并启用，Models 服务也需要启用"
            raise ValueError(reason)
        for label, selected in bindings:
            if selected is None and label == "正式模型":
                reason = "Harness 的正式模型必须已配置并启用，Models 服务也需要启用"
                raise ValueError(reason)
            if selected is None:
                continue
            supplier = self.models.suppliers.get(selected.supplier)
            model = supplier.models.get(selected.model) if supplier else None
            if not supplier or not supplier.enabled or not model or not model.enabled:
                reason = f"Harness 的{label}必须属于已启用的供应商和模型"
                raise ValueError(reason)
        return self


class Config(BaseModel):
    """Keep native NoneBot configuration and application settings in one file."""

    model_config = ConfigDict(extra="forbid")
    nonebot: dict[str, Any] = Field(
        default_factory=lambda: {
            "driver": "~fastapi+~httpx+~websockets",
            "host": "127.0.0.1",
            "port": 8080,
        }
    )
    plugins: dict[str, dict[str, Any]] = Field(default_factory=dict)
    adapters: dict[str, dict[str, Any]] = Field(default_factory=dict)
    apeiria: Settings = Field(default_factory=Settings)

    @model_validator(mode="after")
    def grouped_extensions(self) -> Config:
        """Validate grouped declarations without inferring installed package state."""
        known = set()
        for section in ("plugins", "adapters"):
            groups = parse_groups(getattr(self, section))
            records = entry_index(groups)
            modules = set(records)
            if known & modules:
                raise ValueError("同一入口不能同时登记为插件和适配器")
            if section == "adapters" and any(
                entry.load == "dependency" for _, entry in records.values()
            ):
                message = "Adapter 入口必须显式启用或关闭"
                raise ValueError(message)
            if section == "plugins" and any(
                entry.load == "disabled" and protects_application_dependency(module)
                for module, (_, entry) in records.items()
            ):
                raise ValueError("应用启动依赖不能设置为关闭")
            known.update(modules)
            setattr(
                self,
                section,
                {
                    owner: group.model_dump(exclude_unset=True)
                    for owner, group in groups.items()
                },
            )
        return self


@dataclass(frozen=True)
class Snapshot:
    """Return validated values and the revision of their original source bytes."""

    config: Config
    revision: str


@dataclass(frozen=True)
class Fragment:
    """Return only one owner's explicitly stored values and the file revision."""

    values: dict[str, Any]
    revision: str
    registered: bool
