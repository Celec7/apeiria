import type { Application } from "@/shared/application";
import type {
  WebConnectionTest,
  WebSettingsUpdate,
  WebSettingsView,
} from "@/features/webtools/types";

/** Create the HTTP boundary for the WebTools capability. */
export function createWebToolsApi(application: Pick<Application, "request">) {
  return {
    /** Read the saved WebTools settings and their current runtime status. */
    readSettings(signal?: AbortSignal): Promise<WebSettingsView> {
      return application.request<WebSettingsView>("/webtools/settings", {
        signal,
      });
    },

    /** Save settings and credential changes against the current revision. */
    saveSettings(
      update: WebSettingsUpdate,
      signal?: AbortSignal,
    ): Promise<WebSettingsView> {
      return application.request<WebSettingsView>("/webtools/settings", {
        method: "PUT",
        body: JSON.stringify(update),
        signal,
      });
    },

    /** Test one configured WebTools connection. */
    testConnection(
      action: WebConnectionTest["action"],
      signal?: AbortSignal,
    ): Promise<WebConnectionTest> {
      return application.request<WebConnectionTest>("/webtools/test", {
        method: "POST",
        body: JSON.stringify({ action }),
        signal,
      });
    },
  };
}
