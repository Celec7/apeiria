export type Protocol = "chat_completions" | "responses" | "anthropic_messages";

export interface ModelSettings {
  enabled: boolean;
  suppliers: Record<string, SupplierSettings>;
  retries: number;
  retry_wait: number;
  shutdown_timeout: number;
  detail_retention_days: number;
  embedding: EmbeddingSettings;
  rerank: RerankSettings;
}

export interface EmbeddingSettings {
  enabled: boolean;
  model: string | null;
}

export interface RerankSettings {
  enabled: boolean;
  model: { supplier: string; model: string } | null;
}

export interface EmbeddingModelOption {
  model: string;
  dimensions: number;
  file_size_gb: number;
  quantized: boolean;
}

export interface EmbeddingPreparation {
  model: string;
  dimensions: number;
  engine: "fastembed";
  engine_version: string;
}

/** Result returned by a user-triggered supplier/model connection test. */
export interface ModelTestResult {
  call_id: string;
  finish: "complete" | "truncated" | "filtered";
  text: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
}

export interface SupplierSettings {
  name: string;
  base_url: string;
  protocol: Protocol;
  rerank_endpoint?: string | null;
  enabled: boolean;
  models: Record<string, ModelSettingsEntry>;
}

export interface ModelSettingsEntry {
  id: string;
  enabled: boolean;
  input_modalities?: string[] | null;
  context_window?: number | null;
  max_output_tokens?: number | null;
  pricing?: Record<string, unknown> | null;
  pricing_currency: string;
}

export interface SettingsView {
  revision: string;
  settings: ModelSettings;
  credentials: Record<string, boolean>;
  applied: boolean;
  running_enabled: boolean | null;
  restart_required: boolean;
}

export interface CatalogEntry {
  supplier_id: string;
  supplier_name: string;
  model_id: string;
  model_name: string;
  protocol: Protocol;
  base_url: string | null;
  description: string | null;
  input_modalities: string[];
  output_modalities: string[];
  supports_tools: boolean | null;
  supports_reasoning: boolean | null;
  supports_structured_output: boolean | null;
  context_window: number | null;
  max_output_tokens: number | null;
  pricing: Record<string, unknown> | null;
  sources: string[];
  stale: boolean;
}

export interface CatalogPage {
  items: CatalogEntry[];
  total: number;
  offset: number;
  limit: number;
}

export interface SupplierPreset {
  id: string;
  supplier_id: string;
  name: string;
  protocol: Protocol;
  base_url: string;
  homepage: string | null;
}

export interface SupplierModelListing {
  status: "available" | "empty" | "unsupported" | "failed";
  models: { id: string; name: string }[];
  error_code: string | null;
}

export function copySettings(settings: ModelSettings): ModelSettings {
  return JSON.parse(JSON.stringify(settings)) as ModelSettings;
}

export function emptySettings(): ModelSettings {
  return {
    enabled: false,
    suppliers: {},
    retries: 2,
    retry_wait: 30,
    shutdown_timeout: 30,
    detail_retention_days: 90,
    embedding: { enabled: false, model: null },
    rerank: { enabled: false, model: null },
  };
}
