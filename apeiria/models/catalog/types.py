"""Expose pure model catalog values."""

from typing import Literal

from pydantic import Field

from apeiria.models.catalog.data import (
    CatalogBundle,
    CatalogEntry,
    CatalogError,
    CatalogPage,
    CatalogRefreshResult,
    CatalogStatus,
    SupplierPreset,
    build_catalog,
)
from apeiria.models.types import Value

__all__ = [
    "CatalogBundle",
    "CatalogEntry",
    "CatalogError",
    "CatalogPage",
    "CatalogRefreshResult",
    "CatalogStatus",
    "ModelListErrorCode",
    "SupplierModel",
    "SupplierModelListing",
    "SupplierPreset",
    "build_catalog",
]

_MODEL_ID_LENGTH = 512
_MODEL_NAME_LENGTH = 512

type ModelListErrorCode = Literal[
    "invalid_credential",
    "unauthorized",
    "rate_limited",
    "timeout",
    "network_error",
    "redirect_rejected",
    "upstream_error",
    "invalid_response",
    "response_too_large",
    "too_many_models",
    "pagination_error",
]


class SupplierModel(Value):
    """Describe one model ID returned by a configured supplier endpoint."""

    id: str = Field(min_length=1, max_length=_MODEL_ID_LENGTH)
    name: str = Field(min_length=1, max_length=_MODEL_NAME_LENGTH)


class SupplierModelListing(Value):
    """Report a supplier model-list request without retaining raw responses."""

    status: Literal["available", "empty", "unsupported", "failed"]
    models: tuple[SupplierModel, ...] = ()
    error_code: ModelListErrorCode | None = None
