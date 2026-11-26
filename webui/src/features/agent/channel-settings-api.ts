import type { Application } from "@/shared/application";
import type { AttentionOverride, ChannelAttentionView } from "@/features/agent/types";

/** Create the HTTP boundary for per-conversation Agent settings. */
export function createAgentChannelSettingsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read one conversation's overrides and effective settings. */
    readAttention(
      channelId: string,
      signal?: AbortSignal,
    ): Promise<ChannelAttentionView> {
      return application.request<ChannelAttentionView>(
        `/agent/channels/${encodeURIComponent(channelId)}/attention`,
        { signal },
      );
    },

    /** Save overrides against the currently displayed revision. */
    saveAttention(
      channelId: number,
      expectedRevision: number,
      overrides: AttentionOverride,
      signal?: AbortSignal,
    ): Promise<ChannelAttentionView> {
      return application.request<ChannelAttentionView>(
        `/agent/channels/${channelId}/attention`,
        {
          method: "PUT",
          signal,
          body: JSON.stringify({
            expected_revision: expectedRevision,
            overrides,
          }),
        },
      );
    },
  };
}
