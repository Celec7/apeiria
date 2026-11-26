export interface ModelChoice {
  value: string;
  label: string;
  available: boolean;
}

export interface ModelRef {
  supplier: string;
  model: string;
}

/** Describe pacing for non-direct participation opportunities. */
export interface AttentionSettings {
  proactive: boolean;
  talkativeness: number;
  capacity: number;
  refill_seconds: number;
  minimum_interval_seconds: number;
  reply_cooldown_seconds: number;
}

export interface AgentSettings {
  enabled: boolean;
  context_mode: "session" | "heuristic";
  model: ModelRef | null;
  allow_mention_all: boolean;
  review_model: ModelRef | null;
  judgment_enabled: boolean;
  judgment_model: ModelRef | null;
  watchdog_model: ModelRef | null;
  watchdog_interval_steps: number;
  attention: AttentionSettings;
  debounce_seconds: number;
  max_wait_seconds: number;
  timeout: number;
  max_steps: number;
  shutdown_timeout: number;
}

export interface AgentSettingsView {
  revision: string;
  settings: AgentSettings;
  models: ModelChoice[];
  models_enabled: boolean;
  applied: boolean | null;
  running_settings: AgentSettings | null;
}

/** Keep explicit local values distinct from following global defaults. */
export interface AttentionOverride {
  proactive: boolean | null;
  talkativeness: number | null;
}

export interface ChannelAttentionView {
  configuration: {
    channel_id: number;
    revision: number;
    overrides: AttentionOverride;
  };
  defaults: AttentionSettings;
  effective: AttentionSettings;
}

export interface RunObservation {
  run_id: string;
  channel_id: number;
  mode: "session" | "heuristic";
  trigger: "message" | "interaction" | "scheduled" | "mixed";
  outcome: string;
  started_at_ms: number;
  ended_at_ms: number;
  duration_ms: number;
  retention_at_ms: number;
  error_code?: string | null;
  error_message?: string | null;
  inputs: { id: number; channel_id: number; seq: number }[];
  interactions: { id: number; channel_id: number }[];
  task_sources: { id: number; channel_id: number; seq: number }[];
  steps: {
    step_id: string;
    model: string | null;
    call_id: string | null;
    status: "running" | "finished" | "failed";
    finish: string | null;
    code: string | null;
    started_at_ms: number;
    ended_at_ms: number | null;
    tools: string[];
  }[];
  tools: {
    owner: string;
    name: string;
    status:
      | "running"
      | "success"
      | "not_executed"
      | "failed"
      | "partial"
      | "unknown"
      | "cancelled";
    started_at_ms: number | null;
    ended_at_ms: number | null;
  }[];
  deliveries: { status: "sent" | "failed" | "unknown"; code: string | null }[];
}

export interface DailyObservation {
  day: string;
  mode: "session" | "heuristic";
  trigger: "message" | "interaction" | "scheduled" | "mixed";
  dimension: "run" | "model" | "tool" | "delivery";
  value: string;
  result: string;
  count: number;
  duration_ms: number;
}

export interface RunTraceEvent {
  event_id: number;
  at_ms: number;
  kind: string;
  step_id: string | null;
  call_id: string | null;
  task_id: string | null;
  tool: {
    owner: string;
    name: string;
    wire_name: string;
    version: string;
    registration_id: string;
    effects: "read" | "action";
    background: boolean;
    repeatable: boolean;
  } | null;
  status: string | null;
  outcome: string | null;
  finish: string | null;
  code: string | null;
}

export interface RunTracePage {
  items: RunTraceEvent[];
  next_after: number | null;
}

export interface RunInspection {
  summary: RunObservation;
  timeline: RunTracePage;
}

export interface RunMaterialChunk {
  state: "available" | "expired" | "missing" | "not_recorded";
  format: string | null;
  text: string | null;
  offset: number;
  total: number | null;
  next_offset: number | null;
  expires_at_ms: number | null;
}
