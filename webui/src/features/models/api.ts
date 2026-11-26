import type { Application } from "@/shared/application";
import type { ModelSettings, SettingsView } from "@/features/models/types";

export type ModelCredentialUpdate =
  | { action: "replace"; secret: string }
  | { action: "clear" };

/** Settings payload accepted by the Models owner. */
export interface ModelSettingsUpdate {
  expected_revision: string;
  settings: ModelSettings;
  credential_updates: Record<string, ModelCredentialUpdate>;
}

/** Create the HTTP boundary for shared model settings. */
export function createModelsApi(application: Pick<Application, "request">) {
  return {
    /** Read model settings and their applied status. */
    readSettings(signal?: AbortSignal): Promise<SettingsView> {
      return application.request<SettingsView>("/models/settings", { signal });
    },

    /** Save model settings against the revision shown to the user. */
    saveSettings(
      update: ModelSettingsUpdate,
      signal?: AbortSignal,
    ): Promise<SettingsView> {
      return application.request<SettingsView>("/models/settings", {
        method: "PUT",
        body: JSON.stringify(update),
        signal,
      });
    },
  };
}
