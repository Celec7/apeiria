import type { WebProvider } from "./types";

/** Human-readable names shared by web-tool settings and summaries. */
export const providerLabels: Record<WebProvider, string> = {
  deepseek: "DeepSeek",
  tavily: "Tavily",
  exa: "Exa",
  jina: "Jina Reader",
};
