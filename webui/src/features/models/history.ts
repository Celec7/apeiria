export type CallStatus =
  | "running"
  | "complete"
  | "truncated"
  | "filtered"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface Usage {
  input_tokens: number | null;
  output_tokens: number | null;
  cached_input_tokens: number | null;
  cache_creation_input_tokens: number | null;
  reasoning_tokens: number | null;
  input_items?: number | null;
  input_characters?: number | null;
  candidates?: number | null;
  rerank_units?: number | null;
}

export interface CallSummary {
  id: string;
  supplier: string;
  model: string;
  upstream_model: string;
  caller: string;
  purpose: string;
  status: CallStatus;
  started_at_ms: number;
  ended_at_ms: number | null;
  error_code: string | null;
  usage: Usage;
  estimated_cost: string | null;
  cost_currency: string | null;
  cost_status: "complete" | "partial" | "unknown";
  attempt_count: number;
}

export interface CallPage {
  items: CallSummary[];
  next_started_at_ms: number | null;
  next_id: string | null;
}

export interface CallAttempt {
  id: string;
  number: number;
  status: CallStatus;
  started_at_ms: number;
  ended_at_ms: number | null;
  error_code: string | null;
  request_id: string | null;
  usage: Usage;
  estimated_cost: string | null;
  cost_currency: string | null;
  cost_status: "complete" | "partial" | "unknown";
  price_snapshot: Record<string, unknown>;
}

export interface CallDetail {
  call: CallSummary;
  config_hash: string;
  attempts: CallAttempt[];
}

export interface DailyRecord {
  day: string;
  supplier: string;
  model: string;
  caller: string;
  purpose: string;
  status: CallStatus;
  level: "call" | "attempt";
  count: number;
  usage: Record<string, [number, number]>;
  cost: Record<
    string,
    { amount: string; complete: number; partial: number; unknown: number }
  >;
  elapsed_ms: number;
  minimum_ms: number;
  maximum_ms: number;
}

export interface DailyPage {
  items: DailyRecord[];
  total: number;
  offset: number;
  limit: number;
}
