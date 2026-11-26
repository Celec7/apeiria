export interface Change {
  status: string;
  path: string;
  original: string | null;
}

export interface Snapshot {
  head: string;
  branch: string | null;
  changes: Change[];
  revision: string;
}

export interface Commit {
  id: string;
  subject: string;
  timestamp: number;
}

export interface Reference {
  name: string;
  kind: "branch" | "remote" | "tag";
  object_id: string;
}

export interface ReleaseAsset {
  url: string;
  sha256: string;
  backend_version: string;
  source_revision: string;
}

export interface ReleaseEntry {
  tag: string;
  version: string;
  prerelease: boolean;
  commit: Commit;
  notes: string;
  notes_source: string;
  frontend?: ReleaseAsset | null;
}

export interface ReleaseCatalog {
  remote: string;
  current: string;
  recommended: string | null;
  fetched_at: number | null;
  stale: boolean;
  include_prerelease: boolean;
  refresh_error: string | null;
  releases: ReleaseEntry[];
}

export interface Preview {
  source: Snapshot;
  target: Commit;
  incoming: number;
  outgoing: number;
  changes: Change[];
  protected_paths: string[];
  submodules: string[];
  untracked_conflicts: string[];
  branch: { name: string; head: string | null; upstream: string | null } | null;
}

export type UpdateChannel = "stable" | "dev";
export type UpdatePhase =
  | "prepared"
  | "applying"
  | "verifying"
  | "committed"
  | "rolled_back"
  | "failed";

export interface UpdateRecord {
  id: string;
  channel: UpdateChannel;
  target_ref: string;
  preview: Preview;
  frontend_kind: "release" | "build";
  frontend: ReleaseAsset | null;
  frontend_dist: string | null;
  database_backup: string | null;
  previous_dist: string | null;
  phase: UpdatePhase;
  token_expires_at: number;
  error: string | null;
  created_at: number;
  updated_at: number;
}

export interface Progress {
  id: string;
  phase: UpdatePhase;
  target_ref: string;
  error: string | null;
  updated_at: number;
  logs: string[];
}

export interface PreviewResponse {
  record: UpdateRecord;
  token: string;
}

export const terminalPhases: Partial<Record<UpdatePhase, true>> = {
  committed: true,
  rolled_back: true,
  failed: true,
};

/** Format a Git object id with the conventional seven-character short form. */
export function shortCommit(value: string): string {
  return value.slice(0, 7);
}

export const phaseLabels: Record<UpdatePhase, string> = {
  prepared: "等待确认",
  applying: "正在切换源码",
  verifying: "正在验证新实例",
  committed: "更新完成",
  rolled_back: "已回滚",
  failed: "更新与回滚均需人工处理",
};
