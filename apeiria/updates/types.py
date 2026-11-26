"""Define Git preview, release and update boundary value types."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PREFLIGHT_REPORT_ENV = "APEIRIA_PREFLIGHT_REPORT"
PREFLIGHT_REPORT_PATH = "data/preflight-plugins.json"


class UpdateError(ValueError):
    """Report unavailable Git state or a preview that could not be verified."""


class Change(BaseModel):
    """Describe a source path and its native Git status without quoting ambiguity."""

    model_config = ConfigDict(frozen=True)
    status: str
    path: str
    original: str | None = None


class Commit(BaseModel):
    """Describe an immutable commit identity and its human-readable subject."""

    model_config = ConfigDict(frozen=True)
    id: str
    subject: str
    timestamp: int


class Snapshot(BaseModel):
    """Bind HEAD, branch, index and actual changed file bytes to one revision."""

    model_config = ConfigDict(frozen=True)
    head: str
    branch: str | None
    changes: tuple[Change, ...]
    revision: str


class Reference(BaseModel):
    """Describe a local branch, remote-tracking ref or tag object."""

    model_config = ConfigDict(frozen=True)
    name: str
    kind: Literal["branch", "remote", "tag"]
    object_id: str


class Branch(BaseModel):
    """Bind a selected local destination and its previewed tip and upstream."""

    model_config = ConfigDict(frozen=True)
    name: str
    head: str | None
    upstream: str | None = None


class Preview(BaseModel):
    """Pair a verified worktree snapshot with an exact candidate and change risks."""

    model_config = ConfigDict(frozen=True)
    source: Snapshot
    target: Commit
    incoming: int
    outgoing: int
    changes: tuple[Change, ...]
    protected_paths: tuple[str, ...]
    submodules: tuple[str, ...]
    untracked_conflicts: tuple[str, ...]
    branch: Branch | None = None


class Asset(BaseModel):
    """Bind a repository release asset to its server-provided archive digest."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    url: str = Field(max_length=4096)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Bundle(Asset):
    """Pin a paired interface archive to the exact application commit and version."""

    source_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    backend_version: str = Field(min_length=1, max_length=128)


class Release(BaseModel):
    """Describe one SemVer tag and its selected explanation source."""

    model_config = ConfigDict(frozen=True)
    tag: str
    version: str
    prerelease: bool
    commit: Commit
    notes: str
    notes_source: str
    frontend: Bundle | None = None


class Catalog(BaseModel):
    """Return available tags, stable recommendation and cache freshness."""

    model_config = ConfigDict(frozen=True)
    remote: str
    current: str
    recommended: str | None
    fetched_at: float | None
    stale: bool
    include_prerelease: bool
    refresh_error: str | None = None
    releases: tuple[Release, ...]


class CandidateInputs(BaseModel):
    """Identify the exact configuration and dependency project used in preflight."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    config_revision: str
    extension_revision: str | None


class CandidatePluginFailure(BaseModel):
    """Describe a plugin load failure reported by the isolated process."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    module: str = Field(min_length=1, max_length=256, pattern=r"^[\w.-]+$")
    code: str = Field(min_length=1, max_length=128, pattern=r"^[\w]+$")
