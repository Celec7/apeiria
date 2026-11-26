"""Construct one protocol client without importing optional SDKs eagerly."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apeiria.models.config import SupplierConfig
    from apeiria.models.protocols.base import Client


def build_client(supplier: SupplierConfig, key: str, config_hash: str) -> Client:
    """Create the configured protocol client for one supplier binding."""
    if supplier.protocol == "chat_completions":
        from apeiria.models.protocols.chat import Chat

        return Chat(supplier.base_url, key)
    if supplier.protocol == "responses":
        from apeiria.models.protocols.responses import Responses

        return Responses(supplier.base_url, key, config_hash)
    from apeiria.models.protocols.anthropic import AnthropicMessages

    return AnthropicMessages(supplier.base_url, key, config_hash)
