import type { Application } from "@/shared/application";
import type { AgentSettings, AgentSettingsView } from "@/features/agent/types";

/** Describe an Agent settings update guarded by the revision shown to the user. */
export interface AgentSettingsUpdate {
  expected_revision: string;
  settings: AgentSettings;
}

/** Create the HTTP boundary for Agent settings. */
export function createAgentSettingsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read the saved settings and the runtime state visible to the user. */
    read(signal?: AbortSignal): Promise<AgentSettingsView> {
      return application.request<AgentSettingsView>("/agent/settings", {
        signal,
      });
    },

    /** Save settings against the revision used to create the current draft. */
    save(
      update: AgentSettingsUpdate,
      signal?: AbortSignal,
    ): Promise<AgentSettingsView> {
      return application.request<AgentSettingsView>("/agent/settings", {
        method: "PUT",
        body: JSON.stringify(update),
        signal,
      });
    },
  };
}
