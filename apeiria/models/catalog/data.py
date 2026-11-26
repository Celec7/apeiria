"""Normalize source catalogs into stable model and supplier values."""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import Field, JsonValue, TypeAdapter

from apeiria.models.types import Value

Protocol = Literal["chat_completions", "responses", "anthropic_messages"]
CatalogSource = Literal["models.dev", "pi"]

SUPPORTED_PROTOCOLS: dict[str, Protocol] = {
    "chat-completions": "chat_completions",
    "openai-completions": "chat_completions",
    "responses": "responses",
    "openai-responses": "responses",
    "messages": "anthropic_messages",
    "anthropic-messages": "anthropic_messages",
}
PROTOCOL_LABELS = {
    "chat_completions": "OpenAI Chat Completions",
    "responses": "OpenAI Responses",
    "anthropic_messages": "Anthropic Messages",
}
_AUTH_FLOW_PRESET_EXCLUSIONS = frozenset({"github-copilot", "opencode", "opencode-go"})

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class CatalogError(ValueError):
    """Report a safe model-catalog lookup, validation or refresh failure."""

    def __init__(self, code: str, message: str) -> None:
        """Retain a stable code without exposing request details or upstream bodies."""
        super().__init__(message)
        self.code = code


class CatalogEntry(Value):
    """Describe one supplier model over one supported protocol."""

    supplier_id: str = Field(min_length=1, max_length=128)
    supplier_name: str = Field(min_length=1, max_length=256)
    model_id: str = Field(min_length=1, max_length=512)
    model_name: str = Field(min_length=1, max_length=512)
    protocol: Protocol
    base_url: str | None = Field(default=None, max_length=2048)
    description: str | None = Field(default=None, max_length=8192)
    input_modalities: tuple[str, ...] = Field(default=(), max_length=32)
    output_modalities: tuple[str, ...] = Field(default=(), max_length=32)
    supports_tools: bool | None = None
    supports_reasoning: bool | None = None
    supports_structured_output: bool | None = None
    context_window: int | None = Field(default=None, gt=0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    pricing: dict[str, JsonValue] | None = None
    sources: tuple[CatalogSource, ...] = Field(min_length=1, max_length=2)
    stale: bool = False


class SupplierPreset(Value):
    """Describe a safe-to-prefill supplier connection template."""

    id: str = Field(min_length=1, max_length=256)
    supplier_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    protocol: Protocol
    base_url: str = Field(min_length=1, max_length=2048)
    homepage: str | None = Field(default=None, max_length=2048)


class CatalogBundle(Value):
    """Hold a validated, generated offline catalog and its source identities."""

    schema_version: Literal[1] = 1
    pi_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    pi_catalog_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    models_dev_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    entries: tuple[CatalogEntry, ...] = Field(min_length=1)
    presets: tuple[SupplierPreset, ...]


class CatalogPage(Value):
    """Return one stable page of locally available model candidates."""

    items: tuple[CatalogEntry, ...]
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)


class CatalogStatus(Value):
    """Summarize bundled data, the last good refresh and cache diagnostics."""

    bundled_model_count: int = Field(ge=0)
    model_count: int = Field(ge=0)
    stale_model_count: int = Field(ge=0)
    preset_count: int = Field(ge=0)
    cached_at: datetime | None = None
    models_dev_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    cache_error: str | None = None


class CatalogRefreshResult(Value):
    """Report the validated source snapshot published to the local cache."""

    refreshed_at: datetime
    model_count: int = Field(ge=1)
    skipped_count: int = Field(ge=0)
    models_dev_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class _ModelFacts:
    """Collect source-independent model facts before protocol expansion."""

    supplier_id: str
    supplier_name: str
    model_id: str
    model_name: str
    description: str | None = None
    input_modalities: tuple[str, ...] = ()
    output_modalities: tuple[str, ...] = ()
    supports_tools: bool | None = None
    supports_reasoning: bool | None = None
    supports_structured_output: bool | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    pricing: dict[str, JsonValue] | None = None


def build_catalog(
    models_dev: object,
    pi_catalog: object,
    *,
    pi_revision: str,
    models_dev_sha256: str,
    pi_catalog_sha256: str,
) -> CatalogBundle:
    """Normalize pinned Pi output and a models.dev snapshot into one bundle.

    Args:
        models_dev: Parsed models.dev v2 provider mapping.
        pi_catalog: Parsed Pi ``models.all.json`` provider mapping.
        pi_revision: Full commit hash used to generate the Pi catalog.
        models_dev_sha256: Digest of the exact models.dev snapshot bytes.
        pi_catalog_sha256: Digest of the exact Pi catalog JSON bytes.

    Returns:
        A validated bundle with stable ordering and explicit source metadata.

    Raises:
        CatalogError: If either source is malformed or contains no usable models.
    """
    models_dev_entries, _ = _models_dev_entries(models_dev)
    pi_entries = _pi_entries(pi_catalog, models_dev)
    entries = _merge_sources(models_dev_entries, pi_entries)
    if not entries:
        raise CatalogError("empty_catalog", "模型目录没有可用的聊天模型")
    presets = _supplier_presets(pi_entries, models_dev)
    return CatalogBundle(
        pi_revision=pi_revision,
        pi_catalog_sha256=pi_catalog_sha256,
        models_dev_sha256=models_dev_sha256,
        entries=entries,
        presets=presets,
    )


def _mapping(value: object) -> Mapping[str, object] | None:
    """Narrow untrusted JSON values to string-keyed mappings."""
    if isinstance(value, Mapping) and all(isinstance(key, str) for key in value):
        return value
    return None


def _string(value: object, *, maximum: int = 8192) -> str | None:
    """Return a non-empty bounded string from an untrusted JSON value."""
    if isinstance(value, str) and value.strip() and len(value) <= maximum:
        return value.strip()
    return None


def _integer(value: object) -> int | None:
    """Return a positive integer without accepting booleans or floats."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _boolean(value: object) -> bool | None:
    """Return a boolean field only when the upstream explicitly provides one."""
    return value if isinstance(value, bool) else None


def _json_object(value: Mapping[str, object] | None) -> dict[str, JsonValue] | None:
    """Validate an upstream object as JSON-compatible retained metadata."""
    if value is None:
        return None
    return _JSON_OBJECT.validate_python(dict(value))


def _strings(value: object) -> tuple[str, ...]:
    """Keep bounded, non-empty string values from an upstream modality list."""
    if not isinstance(value, list):
        return ()
    return tuple(item for raw in value if (item := _string(raw, maximum=128)))[:32]


def _safe_url(value: object) -> str | None:
    """Keep plain HTTP(S) endpoints and exclude credential or variable templates."""
    url = _catalog_url(value)
    if url is not None and "{" not in url and "}" not in url:
        return url
    return None


def _catalog_url(value: object) -> str | None:
    """Keep non-secret HTTP(S) endpoints, including account path placeholders."""
    from urllib.parse import urlsplit

    url = _string(value, maximum=2048)
    if not url:
        return None
    try:
        parts = urlsplit(url)
        if (
            parts.scheme in {"http", "https"}
            and parts.hostname
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
        ):
            return url.rstrip("/")
    except ValueError:
        return None
    return None


def _api_candidates(
    facts: _ModelFacts,
    apis: object,
    *,
    source: CatalogSource,
) -> tuple[CatalogEntry, ...]:
    """Build one catalog entry per supported protocol listed by a source."""
    api_mapping = _mapping(apis)
    if api_mapping is None:
        return ()
    result: list[CatalogEntry] = []
    for api_name, api_value in api_mapping.items():
        protocol = SUPPORTED_PROTOCOLS.get(api_name)
        api = _mapping(api_value)
        if protocol is None or api is None:
            continue
        base_url = _catalog_url(api.get("base_url", api.get("baseUrl")))
        result.append(
            CatalogEntry(
                supplier_id=facts.supplier_id,
                supplier_name=facts.supplier_name,
                model_id=facts.model_id,
                model_name=facts.model_name,
                protocol=protocol,
                base_url=base_url,
                description=facts.description,
                input_modalities=facts.input_modalities,
                output_modalities=facts.output_modalities,
                supports_tools=facts.supports_tools,
                supports_reasoning=facts.supports_reasoning,
                supports_structured_output=facts.supports_structured_output,
                context_window=facts.context_window,
                max_output_tokens=facts.max_output_tokens,
                pricing=facts.pricing,
                sources=(source,),
            )
        )
    return tuple(result)


def _models_dev_entries(value: object) -> tuple[tuple[CatalogEntry, ...], int]:
    """Normalize supported chat models from a models.dev v2 provider mapping."""
    providers = _mapping(value)
    if providers is None or not providers:
        raise CatalogError("invalid_source", "模型目录数据格式无效")
    entries: list[CatalogEntry] = []
    skipped = 0
    for provider_key, raw_provider in providers.items():
        provider = _mapping(raw_provider)
        provider_id = (provider.get("id") if provider else None) or provider_key
        supplier_id = _string(provider_id, maximum=128)
        if provider is None or not supplier_id:
            skipped += 1
            continue
        supplier_name = (
            _string(provider.get("name"), maximum=256)
            or supplier_id.replace("-", " ").title()
        )
        raw_models = _mapping(provider.get("models"))
        if raw_models is None:
            skipped += 1
            continue
        for model_key, raw_model in raw_models.items():
            model = _mapping(raw_model)
            if model is None or model.get("type") != "chat":
                skipped += 1
                continue
            model_id = _string(model.get("id") or model_key, maximum=512)
            model_name = _string(model.get("name"), maximum=512) or model_id
            modalities = _mapping(model.get("modalities"))
            capabilities = _mapping(model.get("capabilities"))
            tools = _mapping(capabilities.get("tools")) if capabilities else None
            reasoning = (
                _mapping(capabilities.get("reasoning")) if capabilities else None
            )
            limits = _mapping(model.get("limit"))
            cost = _mapping(model.get("cost"))
            description = _string(model.get("description"))
            if not model_id or not model_name:
                skipped += 1
                continue
            facts = _ModelFacts(
                supplier_id=supplier_id,
                supplier_name=supplier_name,
                model_id=model_id,
                model_name=model_name,
                description=description,
                input_modalities=_strings(
                    modalities.get("input") if modalities else None
                ),
                output_modalities=_strings(
                    modalities.get("output") if modalities else None
                ),
                supports_tools=_boolean(tools.get("supported") if tools else None),
                supports_reasoning=_boolean(
                    reasoning.get("supported") if reasoning else None
                ),
                supports_structured_output=_boolean(
                    capabilities.get("structured_output") if capabilities else None
                ),
                context_window=_integer(limits.get("context") if limits else None),
                max_output_tokens=_integer(limits.get("output") if limits else None),
                pricing=_json_object(cost),
            )
            entries.extend(
                _api_candidates(facts, model.get("api"), source="models.dev")
            )
    if not entries:
        raise CatalogError("empty_catalog", "模型目录没有可用的聊天模型")
    return _deduplicate(entries), skipped


def _pi_entries(pi_catalog: object, models_dev: object) -> tuple[CatalogEntry, ...]:
    """Normalize supported chat candidates from Pi's public JSON export."""
    providers = _mapping(pi_catalog)
    if providers is None or not providers:
        raise CatalogError("invalid_pi_catalog", "Pi 模型目录数据格式无效")
    model_providers = _mapping(models_dev) or {}
    result: list[CatalogEntry] = []
    for raw_supplier_id, raw_models in providers.items():
        supplier_id = _string(raw_supplier_id, maximum=128)
        if not supplier_id or not isinstance(raw_models, list):
            continue
        source_provider = _mapping(model_providers.get(supplier_id))
        supplier_name = (
            _string(
                source_provider.get("name") if source_provider else None, maximum=256
            )
            or supplier_id.replace("-", " ").title()
        )
        for raw_model in raw_models:
            model = _mapping(raw_model)
            if model is None or model.get("type", "chat") != "chat":
                continue
            model_id = _string(model.get("id"), maximum=512)
            model_name = _string(model.get("name"), maximum=512) or model_id
            if not model_id or not model_name:
                continue
            modalities = model.get("input")
            input_modalities = _strings(modalities)
            cost = _mapping(model.get("cost"))
            facts = _ModelFacts(
                supplier_id=supplier_id,
                supplier_name=supplier_name,
                model_id=model_id,
                model_name=model_name,
                input_modalities=input_modalities,
                supports_reasoning=_boolean(model.get("reasoning")),
                context_window=_integer(model.get("contextWindow")),
                max_output_tokens=_integer(model.get("maxTokens")),
                pricing=_json_object(cost),
            )
            result.extend(
                _api_candidates(
                    facts,
                    {model.get("api"): {"baseUrl": model.get("baseUrl")}},
                    source="pi",
                )
            )
    return _deduplicate(result)


def _supplier_presets(
    entries: tuple[CatalogEntry, ...], models_dev: object
) -> tuple[SupplierPreset, ...]:
    """Create templates only for Pi providers with a usable single-key endpoint."""
    providers = _mapping(models_dev) or {}
    endpoints: dict[tuple[str, Protocol, str], CatalogEntry] = {}
    for entry in entries:
        if entry.supplier_id in _AUTH_FLOW_PRESET_EXCLUSIONS:
            continue
        base_url = _safe_url(entry.base_url)
        if base_url is not None:
            endpoints.setdefault((entry.supplier_id, entry.protocol, base_url), entry)
    protocol_counts: dict[str, int] = {}
    for supplier_id, _, _ in endpoints:
        protocol_counts[supplier_id] = protocol_counts.get(supplier_id, 0) + 1
    presets: list[SupplierPreset] = []
    supplier_protocol_counts: dict[tuple[str, Protocol], int] = {}
    for supplier_id, protocol, _ in endpoints:
        key = (supplier_id, protocol)
        supplier_protocol_counts[key] = supplier_protocol_counts.get(key, 0) + 1
    for (supplier_id, protocol, base_url), entry in sorted(endpoints.items()):
        provider = _mapping(providers.get(supplier_id))
        homepage = _safe_url(provider.get("doc") if provider else None)
        name = entry.supplier_name
        suffix = PROTOCOL_LABELS[protocol]
        if protocol_counts[supplier_id] > 1:
            name = f"{name} · {suffix}"
        preset_id = f"{supplier_id}:{protocol}"
        if supplier_protocol_counts[(supplier_id, protocol)] > 1:
            endpoint_hash = hashlib.sha256(base_url.encode()).hexdigest()[:8]
            preset_id = f"{preset_id}:{endpoint_hash}"
        presets.append(
            SupplierPreset(
                id=preset_id,
                supplier_id=supplier_id,
                name=name,
                protocol=protocol,
                base_url=base_url,
                homepage=homepage,
            )
        )
    return tuple(presets)


def _deduplicate(
    entries: list[CatalogEntry] | tuple[CatalogEntry, ...],
) -> tuple[CatalogEntry, ...]:
    """Keep deterministic unique supplier/model/protocol candidates."""
    by_key: dict[tuple[str, str, Protocol], CatalogEntry] = {}
    for entry in entries:
        key = (entry.supplier_id, entry.model_id, entry.protocol)
        by_key.setdefault(key, entry)
    return tuple(by_key[key] for key in sorted(by_key))


def _merge_sources(
    models_dev: tuple[CatalogEntry, ...], pi_entries: tuple[CatalogEntry, ...]
) -> tuple[CatalogEntry, ...]:
    """Combine model facts with Pi's provider-specific endpoint corrections."""
    models_dev_by_key = {
        (entry.supplier_id, entry.model_id, entry.protocol): entry
        for entry in models_dev
    }
    pi_by_key = {
        (entry.supplier_id, entry.model_id, entry.protocol): entry
        for entry in pi_entries
    }
    merged: dict[tuple[str, str, Protocol], CatalogEntry] = {}
    for key in models_dev_by_key.keys() | pi_by_key.keys():
        model = models_dev_by_key.get(key)
        pi = pi_by_key.get(key)
        if model is None:
            if pi is not None:
                merged[key] = pi
            continue
        if pi is None:
            merged[key] = model
            continue
        merged[key] = model.model_copy(
            update={
                "base_url": pi.base_url or model.base_url,
                "context_window": model.context_window or pi.context_window,
                "max_output_tokens": model.max_output_tokens or pi.max_output_tokens,
                "supports_reasoning": (
                    model.supports_reasoning
                    if model.supports_reasoning is not None
                    else pi.supports_reasoning
                ),
                "pricing": model.pricing,
                "sources": ("models.dev", "pi"),
            }
        )
    return tuple(merged[key] for key in sorted(merged))
