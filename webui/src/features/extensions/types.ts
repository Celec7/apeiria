export type Kind = "plugin" | "adapter";

export type StoreSort = "default" | "dictionary" | "updated";

export type ExtensionRuntime =
  "not_attempted" | "loading" | "loaded" | "failed";

export interface ConfigTarget {
  section: "plugins" | "adapters";
  module: string;
  package: string;
}

export interface ExtensionVariant {
  id: string;
  label: string;
  enabled: boolean;
  runtime: ExtensionRuntime;
  config: ConfigTarget;
  name?: string;
  description?: string;
}

export interface ExtrasView {
  available: string[];
  selected: string[];
  editable: boolean;
}

export type PackageOrigin = "absent" | "managed" | "application" | "dependency";

export type PackageAction = "update" | "uninstall" | "extras";

export type EntryAction = "enable" | "disable" | "configure";

export interface EnvironmentProblem {
  code: string;
  message: string;
}

export interface EnvironmentStatus {
  initialized: boolean;
  healthy: boolean;
  problems: EnvironmentProblem[];
}

export interface ExtensionStatus {
  environment: EnvironmentStatus;
  inventory_error: string | null;
}

export interface EntryCandidate {
  kind: Kind;
  module: string;
  available: boolean;
  enabled: boolean;
}

export interface InstallResult {
  package: { name: string; version?: string | null };
  entries: EntryCandidate[];
  selection_required: boolean;
  restart_required: boolean;
}

export interface ExtensionView {
  id: string;
  kind: Kind;
  origin: "extension" | "application" | "builtin" | "dependency";
  name: string;
  description: string;
  version: string | null;
  enabled: boolean;
  runtime: ExtensionRuntime;
  variants: ExtensionVariant[];
  extras: ExtrasView;
  config: ConfigTarget | null;
  required_by: string[];
  package_actions: PackageAction[];
  entry_actions: EntryAction[];
}

export interface StoreVariant {
  id: string;
  label: string;
}

export interface StoreItem {
  id: string;
  kind: Kind;
  name: string;
  description: string;
  author: string;
  homepage: string | null;
  version: string | null;
  tags: string[];
  official: boolean | null;
  supported_adapters: string[] | null;
  variants: StoreVariant[];
  installed: boolean;
  enabled?: boolean;
  origin: PackageOrigin;
  action: "install" | "open" | "adopt" | "dependency" | "none";
  runtime?: "not_attempted" | "loading" | "loaded" | "failed" | null;
  updated_at?: string | null;
}

export interface StorePage {
  items: StoreItem[];
  total: number;
  offset: number;
  limit: number;
}

export type JobStatus =
  "running" | "succeeded" | "partial" | "failed" | "cancelled";

export interface JobView {
  id: string;
  kind: "install" | "uninstall" | "update" | "switch" | "sync";
  status: JobStatus;
  message: string | null;
  result: unknown;
  error: string | null;
}

export interface UpdateView {
  package: string;
  source: "pypi" | "github" | "local";
  status:
    "available" | "current" | "blocked" | "pinned" | "unavailable" | "failed";
  current_version: string | null;
  candidate_version: string | null;
  current_revision: string | null;
  candidate_revision: string | null;
  reason: string | null;
}

export type Source =
  | { kind: "index"; requirement: string }
  | { kind: "github"; repository: string; revision?: string | null }
  | { kind: "local"; path: string; mode: "copy" | "editable" }
  | { kind: "wheel"; path: string };

export interface InstallIntent {
  kind: Kind;
  source: Source;
  extras?: string[];
  variant?: string | null;
  enabled?: boolean;
}
