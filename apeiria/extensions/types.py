"""Define extension errors and detached values shared by owners and clients."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from apeiria.extension_entries import ExtensionError


class BusyError(ExtensionError):
    """Reject work while another process owns the extension environment."""


Kind = Literal["plugin", "adapter"]
LoadPolicy = Literal["enabled", "dependency", "disabled"]
PackageSource = Literal["index", "editable", "git", "archive", "local", "unknown"]
PackageOrigin = Literal["absent", "managed", "application", "dependency"]
PackageAction = Literal["update", "uninstall", "extras"]
EntryAction = Literal["enable", "disable", "configure"]
StoreAction = Literal["install", "open", "adopt", "dependency", "none"]


class _Value(BaseModel):
    """Forbid unknown fields and keep every shared fact immutable."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class IndexSource(_Value):
    """Install one requirement through the configured package index."""

    kind: Literal["index"] = "index"
    requirement: str = Field(min_length=1, max_length=2048)


class GitHubSource(_Value):
    """Install a GitHub repository, optionally at one revision."""

    kind: Literal["github"] = "github"
    repository: str = Field(min_length=3, max_length=512)
    revision: str | None = Field(default=None, max_length=256)


class LocalSource(_Value):
    """Install a local project as a copied snapshot or editable source."""

    kind: Literal["local"] = "local"
    path: str = Field(min_length=1, max_length=4096)
    mode: Literal["copy", "editable"] = "copy"


class WheelSource(_Value):
    """Install one local wheel without executing a build backend."""

    kind: Literal["wheel"] = "wheel"
    path: str = Field(min_length=1, max_length=4096)


type Source = Annotated[
    IndexSource | GitHubSource | LocalSource | WheelSource,
    Field(discriminator="kind"),
]


class PackageRef(_Value):
    """Identify one distribution independently of its native entries."""

    name: str
    version: str | None = None
    source: PackageSource = "unknown"
    requirement: str | None = None
    extras: tuple[str, ...] = ()


class EntryRef(_Value):
    """Describe one native entry and its saved startup intent."""

    kind: Kind
    module: str
    enabled: bool
    available: bool
    load: LoadPolicy = "enabled"


class EntryCandidate(_Value):
    """Describe one statically discovered native entry before registration."""

    kind: Kind
    module: str
    available: bool = True
    enabled: bool = False


class PackageView(_Value):
    """Group one installed distribution with its configured entries."""

    name: str
    version: str | None
    source: PackageSource
    requirement: str | None = None
    extras: tuple[str, ...] = ()
    entries: tuple[EntryRef, ...] = ()


class EnvironmentProblem(_Value):
    """Name one observable environment problem without exposing internals."""

    code: Literal[
        "not-initialized",
        "invalid-manifest",
        "invalid-lock",
        "missing-venv",
        "missing-archive",
        "lock-drift",
        "shared-conflict",
    ]
    message: str


class EnvironmentStatus(_Value):
    """Describe extension project health using local files only."""

    initialized: bool
    healthy: bool
    manifest_valid: bool
    lock_valid: bool
    venv_present: bool
    lock_drift: bool = False
    shared_conflicts: tuple[str, ...] = ()
    problems: tuple[EnvironmentProblem, ...] = ()


class RuntimeFailure(_Value):
    """Expose a detached failure identity without exception messages."""

    kind: Literal["disabled", "dependency_failed", "load_failed"]
    module: str | None = None
    error_type: str | None = None


class RuntimeEntry(_Value):
    """Describe one observed native entry in the current process."""

    kind: Kind | None = None
    module: str
    state: Literal["not_attempted", "loading", "loaded", "failed"]
    failure: RuntimeFailure | None = None
    dependencies: tuple[str, ...] = ()


class RuntimeState(_Value):
    """Expose current-process observations without providing mutation access."""

    active: bool
    entries: tuple[RuntimeEntry, ...] = ()


class ExtensionState(_Value):
    """Return the read model used by management clients."""

    environment: EnvironmentStatus
    packages: tuple[PackageView, ...]
    runtime: RuntimeState
    inventory_error: str | None = None
    restart_required: bool = False
    config_error: str | None = None


class ConfigTarget(_Value):
    """Name the configuration section, module and owning package."""

    section: Literal["plugins", "adapters"]
    module: str
    package: str


class ExtensionVariant(_Value):
    """Describe one protocol or native module without exposing it as a UI decision."""

    id: str
    label: str
    enabled: bool
    runtime: Literal["not_attempted", "loading", "loaded", "failed"]
    config: ConfigTarget
    name: str = ""
    description: str = ""


class ExtrasView(_Value):
    """Expose optional feature groups without their dependency graph."""

    available: tuple[str, ...] = ()
    selected: tuple[str, ...] = ()
    editable: bool = False


class ExtensionView(_Value):
    """Project one installed plugin or Adapter for the management UI."""

    id: str
    kind: Kind
    origin: Literal["extension", "application", "builtin", "dependency"] = "extension"
    name: str
    description: str = ""
    version: str | None
    enabled: bool
    runtime: Literal["not_attempted", "loading", "loaded", "failed"]
    variants: tuple[ExtensionVariant, ...] = ()
    extras: ExtrasView = Field(default_factory=ExtrasView)
    config: ConfigTarget | None = None
    required_by: tuple[str, ...] = ()
    package_actions: tuple[PackageAction, ...] = ()
    entry_actions: tuple[EntryAction, ...] = ()


class StoreVariant(_Value):
    """Name one installable variant inside a store extension."""

    id: str
    label: str


class StoreItem(_Value):
    """Group store records by distribution while retaining selectable variants."""

    id: str
    kind: Kind
    name: str
    description: str = ""
    author: str = ""
    homepage: str | None = None
    version: str | None = None
    tags: tuple[str, ...] = ()
    official: bool | None = None
    supported_adapters: tuple[str, ...] | None = None
    variants: tuple[StoreVariant, ...] = ()
    installed: bool = False
    enabled: bool = False
    origin: PackageOrigin = "absent"
    action: StoreAction = "install"
    runtime: Literal["not_attempted", "loading", "loaded", "failed"] | None = None
    updated_at: datetime | None = None


class StorePage(_Value):
    """Return one grouped store page with its original query bounds."""

    items: tuple[StoreItem, ...]
    total: int
    offset: int
    limit: int


class StageResult(_Value):
    """Record the outcome of one coordinated mutation phase."""

    status: Literal["skipped", "succeeded", "failed"]
    message: str | None = None


type JobKind = Literal["install", "uninstall", "update", "switch", "sync"]
type JobStatus = Literal["running", "succeeded", "partial", "failed", "cancelled"]


class MutationResult(_Value):
    """Report which owner actions took effect before a job settled."""

    environment: StageResult
    entries: StageResult
    config: StageResult
    warnings: tuple[str, ...] = ()


class InstallResult(_Value):
    """Report one source installation and its entry-selection outcome."""

    package: PackageRef
    entries: tuple[EntryCandidate, ...]
    selection_required: bool
    restart_required: bool
    stages: MutationResult


class UpdateResult(_Value):
    """Report one environment update or version switch."""

    package: PackageRef
    previous_version: str | None = None
    new_entries: tuple[EntryCandidate, ...] = ()
    restart_required: bool = True
    stages: MutationResult


class UninstallResult(_Value):
    """Report environment removal and target-group configuration cleanup."""

    package: str
    package_removed: bool
    config_removed: tuple[EntryRef, ...] = ()
    config_kept: bool = False
    restart_required: bool = True
    stages: MutationResult


class RequirementChange(_Value):
    """Describe an explicit index requirement range or extras edit."""

    specifier: str | None = None
    extras: tuple[str, ...] | None = None


class UpdateView(_Value):
    """Describe one read-only update candidate observation."""

    package: str
    source: Literal["pypi", "github", "local"]
    status: Literal[
        "available",
        "current",
        "blocked",
        "pinned",
        "unavailable",
        "failed",
    ]
    current_version: str | None = None
    candidate_version: str | None = None
    current_revision: str | None = None
    candidate_revision: str | None = None
    reason: str | None = None


class JobView(_Value):
    """Expose a transient execution handle without making it a domain record."""

    id: str
    kind: JobKind
    status: JobStatus
    message: str | None = None
    result: InstallResult | UpdateResult | UninstallResult | None = None
    error: str | None = None
