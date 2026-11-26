"""Define detached attachment views, pages and collector reports."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FileUsage(BaseModel):
    """Report registered file counts and declared bytes without a filesystem scan."""

    model_config = ConfigDict(frozen=True)
    files: int = 0
    bytes: int = 0


class AttachmentStorage(BaseModel):
    """Separate physical blob content from logical references and owners."""

    model_config = ConfigDict(frozen=True)
    observed_at_ms: int
    basis: Literal["registered_metadata"] = "registered_metadata"
    content: FileUsage
    uploads: int
    cache: int
    leases: int
    cached: int


class Attachment(BaseModel):
    """Return one named reference and its immutable content metadata."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=255)
    size: int
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    media_type: str
    source: Literal["upload", "cache"]
    created_at_ms: int


class AttachmentPage(BaseModel):
    """Return one bounded page and the last scanned reference identity."""

    model_config = ConfigDict(frozen=True)
    items: tuple[Attachment, ...]
    after: str | None


class MediaSource(BaseModel):
    """Identify one platform media source without fetching its bytes."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    url: str
    name: str | None = None


class CollectionReport(BaseModel):
    """Report one bounded collector pass without promising full collection."""

    model_config = ConfigDict(frozen=True)
    removed_owners: int = 0
    removed_refs: int = 0
    removed_blobs: int = 0
    removed_files: int = 0
    failed: bool = False
