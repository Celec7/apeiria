"""Own ordered model settings publication and its live application."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from apeiria import config
from apeiria.extensions.activation.loader import config_models
from apeiria.extensions.inventory.presence import present_modules
from apeiria.lifecycle import settle
from apeiria.models import (
    EmbeddingSettings,
    ModelError,
    ModelRef,
    ModelSettings,
    RerankSettings,
    WireCompat,
)
from apeiria.models import (
    ModelConfig as ConfiguredModel,
)
from apeiria.models import (
    SupplierConfig as ConfiguredSupplier,
)

if TYPE_CHECKING:
    from apeiria.credentials import Credentials
    from apeiria.harness.ports import AgentStatus


class SupplierForm(BaseModel):
    """Represent a supplier without its opaque credential reference."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    base_url: str
    protocol: Literal["chat_completions", "responses", "anthropic_messages"] = (
        "chat_completions"
    )
    rerank_endpoint: str | None = None
    enabled: bool = True
    compat: WireCompat | None = None
    models: dict[str, ConfiguredModel] = Field(default_factory=dict)

    def configured(self, credential: str | None) -> ConfiguredSupplier:
        """Build the native supplier value with the server-owned secret reference."""
        return ConfiguredSupplier.model_validate(
            {**self.model_dump(mode="json"), "credential": credential}
        )


class SettingsForm(BaseModel):
    """Represent editable Models settings with no stored secret references."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    suppliers: dict[str, SupplierForm] = Field(default_factory=dict)
    retries: int = Field(default=2, ge=0, le=5)
    retry_wait: float = Field(default=30, ge=0, le=300, allow_inf_nan=False)
    shutdown_timeout: float = Field(default=30, gt=0, le=300, allow_inf_nan=False)
    detail_retention_days: int = Field(default=90, ge=1, le=3650)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    rerank: RerankSettings = Field(default_factory=RerankSettings)

    def configured(self, credentials: dict[str, str | None]) -> ModelSettings:
        """Build validated owner settings using server-retained references."""
        suppliers = {
            identity: supplier.configured(credentials.get(identity))
            for identity, supplier in self.suppliers.items()
        }
        return ModelSettings.model_validate(
            {
                **self.model_dump(mode="json", exclude={"suppliers"}),
                "suppliers": {
                    identity: supplier.model_dump(mode="json")
                    for identity, supplier in suppliers.items()
                },
            }
        )

    @classmethod
    def from_settings(cls, settings: ModelSettings) -> SettingsForm:
        """Create a browser form projection without credential references."""
        values = settings.model_dump(mode="json")
        for supplier in values["suppliers"].values():
            supplier.pop("credential", None)
        return cls.model_validate(values)


class CredentialUpdate(BaseModel):
    """Request replacing or clearing one supplier's credential."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["replace", "clear"]
    secret: SecretStr | None = None


class SettingsDraft(BaseModel):
    """Bind one settings form and secret changes to their source revision."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    settings: SettingsForm
    credential_updates: dict[str, CredentialUpdate] = Field(default_factory=dict)


def resolve_credential_refs(
    identities: Iterable[str],
    updates: Mapping[Any, CredentialUpdate],
    previous: Mapping[str, str | None],
) -> dict[str, str | None]:
    """Resolve retained references before validating or writing any secret."""
    references: dict[str, str | None] = {}
    for identity in identities:
        update = updates.get(identity)
        if update is None:
            references[identity] = previous.get(identity)
        elif update.action == "replace":
            references[identity] = "pending-credential"
        else:
            references[identity] = None
    return references


async def store_credentials(
    credentials: Credentials,
    updates: Mapping[Any, CredentialUpdate],
    references: dict[str, str | None],
) -> None:
    """Persist replacement secrets only after the owner validates its candidate."""
    for update in updates.values():
        if update.action == "replace":
            if update.secret is None or not update.secret.get_secret_value():
                raise config.ConfigError("替换凭据需要提供非空密钥")
        elif update.secret is not None:
            raise config.ConfigError("清除凭据不能包含密钥")
    for identity in sorted(updates, key=str):
        update = updates[identity]
        if update.action == "replace":
            assert update.secret is not None
            references[str(identity)] = await asyncio.to_thread(
                credentials.put, update.secret.get_secret_value()
            )


async def ensure_credentials(
    credentials: Credentials, references: Iterable[str]
) -> None:
    """Reject missing retained credential versions before any publication."""
    for reference in sorted(references):
        await asyncio.to_thread(credentials.get, reference)


class SettingsOwner(Protocol):
    """Bind the coordinator to the Models operations it needs."""

    async def apply_settings(self, settings: ModelSettings) -> None:
        """Apply one validated settings value to future calls."""
        ...

    def settings_snapshot(self) -> ModelSettings:
        """Return the currently published settings."""
        ...


@dataclass(frozen=True, slots=True)
class SettingsSaveResult:
    """Report the saved revision and whether its candidate was applied."""

    saved: config.Fragment
    settings: ModelSettings
    apply_error: Exception | None = None


class ModelSettingsWriter(Protocol):
    """Expose revision-bound model settings submission without lifecycle control."""

    async def submit(self, body: SettingsDraft) -> SettingsSaveResult:
        """Accept one settings save in admission order."""
        ...


class SerializedWrites[Draft, Result]:
    """Admit, order and join one owner's revision-bound write requests."""

    def __init__(
        self,
        save: Callable[[Draft], Awaitable[Result]],
        *,
        disabled: str,
    ) -> None:
        """Bind the owner's save callback and its disabled admission message."""
        self._save = save
        self._disabled = disabled
        self._queue: asyncio.Queue[tuple[Draft, asyncio.Future[Result]] | None] = (
            asyncio.Queue()
        )
        self._worker: asyncio.Task[None] | None = None
        self._accepting = False

    def start(self) -> None:
        """Admit writes after native startup; the worker starts on first use."""
        self._accepting = True

    async def close(self) -> None:
        """Stop admission and let every accepted write settle before shutdown."""
        self._accepting = False
        worker = self._worker
        if worker is None:
            return
        self._queue.put_nowait(None)
        await settle(worker)
        self._worker = None

    async def submit(self, body: Draft) -> Result:
        """Accept one write and await settlement without owning its lifetime."""
        if not self._accepting:
            raise ModelError("disabled", self._disabled)
        if self._worker is None:
            self._worker = asyncio.create_task(self._run())
        result = asyncio.get_running_loop().create_future()
        result.add_done_callback(
            lambda future: None if future.cancelled() else future.exception()
        )
        self._queue.put_nowait((body, result))
        return await asyncio.shield(result)

    async def _run(self) -> None:
        """Process accepted writes in admission order."""
        while True:
            command = await self._queue.get()
            if command is None:
                return
            body, result = command
            try:
                outcome = await self._save(body)
            except Exception as exc:  # noqa: BLE001 - propagate to the waiter.
                result.set_exception(exc)
            else:
                result.set_result(outcome)


class ModelSettingsSaves:
    """Serialize accepted Models settings and publish each candidate once."""

    def __init__(
        self, path: Path, credentials: Credentials, models: SettingsOwner
    ) -> None:
        """Bind one config file, credential store and live settings owner."""
        self._path = path
        self._credentials = credentials
        self._models = models
        self._agent: AgentStatus | None = None
        self._writes = SerializedWrites(self._save, disabled="设置保存未接纳")

    def bind_agent(self, agent: AgentStatus | None) -> None:
        """Bind the running Harness used to guard hot-applied model changes."""
        self._agent = agent

    def start(self) -> None:
        """Admit saves after native startup."""
        self._writes.start()

    async def close(self) -> None:
        """Stop admission and settle accepted saves before shutdown."""
        await self._writes.close()
        self._agent = None

    async def submit(self, body: SettingsDraft) -> SettingsSaveResult:
        """Accept one save and await its settlement without owning its lifetime."""
        return await self._writes.submit(body.model_copy(deep=True))

    async def _save(self, body: SettingsDraft) -> SettingsSaveResult:
        """Recheck the revision, publish one candidate, then apply it."""
        current = config.load(self._path)
        if current.revision != body.expected_revision:
            raise config.ConfigConflictError("配置已被修改，请重新加载后再保存")
        previous = current.config.apeiria.models
        updates = body.credential_updates
        if unknown := set(updates) - set(body.settings.suppliers):
            message = f"凭据更新引用了不存在的供应商：{', '.join(sorted(unknown))}"
            raise config.ConfigError(message)
        refs = resolve_credential_refs(
            body.settings.suppliers,
            updates,
            {
                identity: supplier.credential
                for identity, supplier in previous.suppliers.items()
            },
        )
        candidate = body.settings.configured(refs)
        self._validate_running_bindings(candidate)
        target = config.Target(section="apeiria")
        registered = config_models(current.config)
        values = {**config.read_module(self._path, target).values}
        values["models"] = candidate.model_dump(mode="json")
        config.check_module(
            self._path,
            target,
            values,
            expected_revision=body.expected_revision,
            models=registered,
            present=present_modules(current.config, self._path.parent.parent),
        )
        replaced = frozenset(
            identity
            for identity, update in updates.items()
            if update.action == "replace"
        )
        await self._validate_credentials(candidate, skip_suppliers=replaced)
        await store_credentials(self._credentials, updates, refs)
        settings = body.settings.configured(refs)
        values["models"] = settings.model_dump(mode="json")
        saved = config.save_module(
            self._path,
            target,
            values,
            expected_revision=body.expected_revision,
            models=registered,
            present=present_modules(current.config, self._path.parent.parent),
        )
        try:
            await self._models.apply_settings(settings)
        except Exception as exc:  # noqa: BLE001 - classified by the route snapshot.
            if not isinstance(exc, ModelError):
                from nonebot.log import logger

                logger.exception("Models settings applied with unsettled resources")
            return SettingsSaveResult(saved, settings, exc)
        return SettingsSaveResult(saved, settings)

    def _validate_running_bindings(self, candidate: ModelSettings) -> None:
        """Keep models captured by the running Harness available until restart."""
        if self._agent is None:
            return
        running = self._agent.settings
        if not running.enabled:
            return
        bindings: list[tuple[str, ModelRef | None]] = [
            ("正式模型", running.model),
            ("审查模型", running.review_model),
            ("运行期监督模型", running.watchdog_model),
        ]
        if running.judgment_enabled:
            bindings.append(("参与判断模型", running.judgment_model))
        for label, reference in bindings:
            if reference is None:
                continue
            supplier = candidate.suppliers.get(reference.supplier)
            model = supplier.models.get(reference.model) if supplier else None
            if (
                supplier is None
                or not supplier.enabled
                or model is None
                or not model.enabled
            ):
                message = (
                    f"{label} {reference.supplier}/{reference.model} 仍被运行中的 "
                    "Agent 使用；请先重启应用或修改 Agent 设置并重启，再停用该模型"
                )
                raise config.ConfigError(message)

    async def _validate_credentials(
        self,
        settings: ModelSettings,
        *,
        skip_suppliers: frozenset[str] = frozenset(),
    ) -> None:
        """Reject missing retained key versions before any credential write."""
        references = {
            supplier.credential
            for identity, supplier in settings.suppliers.items()
            if settings.enabled
            and supplier.enabled
            and identity not in skip_suppliers
            and supplier.credential is not None
        }
        await ensure_credentials(self._credentials, references)
