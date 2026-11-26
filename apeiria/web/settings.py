"""Own web settings forms and their revision-bound publication."""

from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from apeiria import config
from apeiria.credentials import Credentials
from apeiria.extensions.activation.loader import config_models
from apeiria.extensions.inventory.presence import present_modules
from apeiria.settings_save import (
    CredentialUpdate,
    SerializedWrites,
    ensure_credentials,
    resolve_credential_refs,
    store_credentials,
)
from apeiria.webtools import Settings
from apeiria.webtools.config import ProviderName


class ProviderForm(BaseModel):
    """Describe an editable web provider without its credential reference."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True


class SettingsForm(BaseModel):
    """Represent web settings without encrypted credential references."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    search_provider: Literal["deepseek", "tavily", "exa"] | None = None
    reader_provider: ProviderName | None = None
    providers: dict[ProviderName, ProviderForm] = Field(default_factory=dict)

    def configured(self, references: dict[str, str | None]) -> Settings:
        """Build the owner settings with server-retained credential versions."""
        return Settings.model_validate(
            {
                **self.model_dump(mode="json"),
                "providers": {
                    name: {
                        "enabled": provider.enabled,
                        "credential": references.get(name),
                    }
                    for name, provider in self.providers.items()
                },
            }
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> SettingsForm:
        """Create a secret-free form projection from owner settings."""
        return cls.model_validate(
            settings.model_dump(mode="json", exclude={"providers"})
            | {
                "providers": {
                    name: {"enabled": provider.enabled}
                    for name, provider in settings.providers.items()
                }
            }
        )


class SettingsDraft(BaseModel):
    """Bind settings and credential changes to one observed config revision."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    settings: SettingsForm
    credential_updates: dict[ProviderName, CredentialUpdate] = Field(
        default_factory=dict
    )


class WebSettingsWriter(Protocol):
    """Expose revision-bound web settings submission without lifecycle control."""

    async def submit(self, body: SettingsDraft) -> tuple[config.Fragment, Settings]:
        """Accept one settings save in admission order."""
        ...


class WebSettingsSaves:
    """Serialize web settings saves without making route readers own the queue."""

    def __init__(self, path: Path, root: Path, credentials: Credentials) -> None:
        """Bind one config file, instance root and credential store."""
        self._path = path
        self._root = root
        self._credentials = credentials
        self._writes = SerializedWrites(self._save, disabled="网页设置保存未接纳")

    def start(self) -> None:
        """Admit web settings writes after startup."""
        self._writes.start()

    async def close(self) -> None:
        """Stop admission and settle accepted writes before shutdown."""
        await self._writes.close()

    async def submit(self, body: SettingsDraft) -> tuple[config.Fragment, Settings]:
        """Accept one revision-bound save in admission order."""
        return await self._writes.submit(body)

    async def _save(self, body: SettingsDraft) -> tuple[config.Fragment, Settings]:
        """Recheck the revision and publish one validated owner fragment."""
        current = config.load(self._path)
        if current.revision != body.expected_revision:
            raise config.ConfigConflictError("配置已被修改，请重新加载后再保存")
        return await _save_settings(
            self._path, body, current, self._root, self._credentials
        )


async def _save_settings(
    path: Path,
    body: SettingsDraft,
    current: config.Snapshot,
    root: Path,
    credentials: Credentials,
) -> tuple[config.Fragment, Settings]:
    """Validate and publish one revision-bound settings owner."""
    updates = body.credential_updates
    if unknown := set(updates) - set(body.settings.providers):
        raise config.ConfigError(
            f"凭据更新引用了未配置的服务：{', '.join(sorted(unknown))}"
        )
    old = current.config.apeiria.webtools
    references = resolve_credential_refs(
        body.settings.providers,
        updates,
        {name: provider.credential for name, provider in old.providers.items()},
    )
    candidate = body.settings.configured(references)
    target = config.Target(section="apeiria")
    values = config.read_module(path, target).values
    values["webtools"] = candidate.model_dump(mode="json")
    config.check_module(
        path,
        target,
        values,
        expected_revision=body.expected_revision,
        models=config_models(current.config),
        present=present_modules(current.config, root),
    )
    replaced = frozenset(
        name for name, update in updates.items() if update.action == "replace"
    )
    await ensure_credentials(
        credentials, _selected_credential_refs(candidate, replaced=replaced)
    )
    await store_credentials(credentials, updates, references)
    settings = body.settings.configured(references)
    values["webtools"] = settings.model_dump(mode="json")
    saved = config.save_module(
        path,
        target,
        values,
        expected_revision=body.expected_revision,
        models=config_models(current.config),
        present=present_modules(current.config, root),
    )
    return saved, settings


def _selected_credential_refs(
    settings: Settings,
    *,
    replaced: frozenset[str],
) -> set[str]:
    """List retained credential versions that the selected providers need."""
    if not settings.enabled:
        return set()
    selected: set[ProviderName] = set()
    if settings.search_provider is not None:
        selected.add(settings.search_provider)
    if settings.reader_provider is not None and settings.reader_provider != "jina":
        selected.add(settings.reader_provider)
    return {
        provider.credential
        for name in selected
        if name not in replaced
        and (provider := settings.providers.get(name)) is not None
        and provider.credential is not None
    }
