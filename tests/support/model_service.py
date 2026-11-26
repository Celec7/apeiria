"""Build an isolated Models service for provider behavior tests."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from apeiria.credentials import Credentials
from apeiria.db import Database, initialize
from apeiria.models import (
    GenerationRequest,
    ModelConfig,
    ModelRef,
    ModelSettings,
    SupplierConfig,
    Text,
    UserMessage,
)
from apeiria.models.service import Models
from tests.support.models import (
    endpoint as endpoint,
)


@asynccontextmanager
async def service(
    tmp_path,
    url,
    *,
    protocol: str = "chat_completions",
    configured_output_tokens: int | None = None,
    model_options: dict[str, Any] | None = None,
    enabled: bool = True,
    **settings: Any,
) -> AsyncGenerator:
    """Own a temporary schema, model instance and their ordered teardown."""
    supplier_options = settings.pop("supplier_options", {})
    path = tmp_path / "models.sqlite"
    initialize(path)
    database = Database(path)
    value = Models(
        ModelSettings(
            enabled=enabled,
            suppliers={
                "local": SupplierConfig(
                    name="Fixture",
                    base_url=url,
                    protocol=protocol,
                    **supplier_options,
                    models={
                        "selected": ModelConfig(
                            id="fixture",
                            max_output_tokens=configured_output_tokens,
                            **(model_options or {}),
                        ),
                        "alternate": ModelConfig(id="other"),
                    },
                )
            },
            **settings,
        ),
        database.gate,
        Credentials(tmp_path / "credentials"),
    )
    try:
        yield value, database
    finally:
        await value.close()
        await database.close()


def request(**values: Any) -> GenerationRequest:
    """Build a public request with fixed attribution and selectable options."""
    model = values.pop("model", ModelRef(supplier="local", model="selected"))
    messages = values.pop(
        "messages", (UserMessage(content=(Text(text="private-prompt"),)),)
    )
    return GenerationRequest(
        model=model,
        messages=messages,
        caller="test.plugin",
        purpose="translate",
        **values,
    )
