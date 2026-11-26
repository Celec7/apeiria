export type WebProvider = "deepseek" | "tavily" | "exa" | "jina";

export interface WebSettings {
  enabled: boolean;
  search_provider: "deepseek" | "tavily" | "exa" | null;
  reader_provider: WebProvider | null;
  providers: Partial<Record<WebProvider, { enabled: boolean }>>;
}

export interface WebSettingsView {
  revision: string;
  settings: WebSettings;
  credentials: Partial<Record<WebProvider, boolean>>;
  applied: boolean | null;
}

/** One explicit credential replacement or removal. */
export type WebCredentialUpdate =
  | { action: "replace"; secret: string }
  | { action: "clear" };

/** Revision-bound settings and credential changes accepted by the WebTools API. */
export interface WebSettingsUpdate {
  expected_revision: string;
  settings: WebSettings;
  credential_updates: Partial<Record<WebProvider, WebCredentialUpdate>>;
}

export interface WebConnectionTest {
  action: "search" | "read";
  provider: WebProvider;
  results?: number;
  characters?: number;
}
