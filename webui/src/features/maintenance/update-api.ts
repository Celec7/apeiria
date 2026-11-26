import type { Application } from "@/shared/application";
import type {
  PreviewResponse,
  Progress,
  Reference,
  ReleaseCatalog,
  Snapshot,
  UpdateChannel,
  UpdateRecord,
} from "./update";

export const UPDATE_TOKEN = "apeiria-update-token";
export const UPDATE_ID = "apeiria-update-id";

/** Create the HTTP boundary for Git preview and update handoff. */
export function createUpdateApi(application: Pick<Application, "request">) {
  return {
    readSnapshot(signal?: AbortSignal): Promise<Snapshot> {
      return application.request<Snapshot>("/updates/status", { signal });
    },

    readReferences(signal?: AbortSignal): Promise<Reference[]> {
      return application.request<Reference[]>("/updates/refs", { signal });
    },

    readReleases(
      includePrerelease: boolean,
      signal?: AbortSignal,
    ): Promise<ReleaseCatalog> {
      return application.request<ReleaseCatalog>(
        `/updates/releases?remote=origin&include_prerelease=${includePrerelease}`,
        { signal },
      );
    },

    checkReleases(
      includePrerelease: boolean,
      signal?: AbortSignal,
    ): Promise<ReleaseCatalog> {
      return application.request<ReleaseCatalog>("/updates/releases/check", {
        method: "POST",
        body: JSON.stringify({
          remote: "origin",
          include_prerelease: includePrerelease,
        }),
        signal,
      });
    },

    preview(
      target: string,
      channel: UpdateChannel,
      signal?: AbortSignal,
    ): Promise<PreviewResponse> {
      return application.request<PreviewResponse>("/updates/preview", {
        method: "POST",
        body: JSON.stringify({ target, channel }),
        signal,
      });
    },

    readRecord(id: string, signal?: AbortSignal): Promise<UpdateRecord> {
      return application.request<UpdateRecord>(
        `/updates/${encodeURIComponent(id)}`,
        { signal },
      );
    },

    apply(
      id: string,
      instanceId: string,
      signal?: AbortSignal,
    ): Promise<UpdateRecord> {
      return application.request<UpdateRecord>(
        `/updates/${encodeURIComponent(id)}/apply`,
        {
          method: "POST",
          body: JSON.stringify({ instance_id: instanceId }),
          signal,
        },
      );
    },

    progress(
      id: string,
      token: string,
      signal?: AbortSignal,
    ): Promise<Progress> {
      return application.request<Progress>(
        `/updates/progress/${encodeURIComponent(id)}`,
        {
          headers: { "X-Apeiria-Update-Token": token },
          signal,
        },
      );
    },
  };
}
