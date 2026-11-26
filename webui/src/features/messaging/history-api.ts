import type { Application } from "@/shared/application";
import type { Message } from "./types";

/** Describe a bounded history read within one conversation. */
export interface MessageHistoryQuery {
  channelId: number;
  limit: number;
  query?: string;
  before?: number;
}

/** Create the HTTP boundary for persisted message history and live updates. */
export function createMessageHistoryApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read one page of persisted messages for the requested conversation. */
    read(
      input: MessageHistoryQuery,
      signal?: AbortSignal,
    ): Promise<Message[]> {
      const params = new URLSearchParams({
        channel_id: String(input.channelId),
        limit: String(input.limit),
      });
      if (input.query) params.set("query", input.query);
      if (input.before !== undefined)
        params.set("before", String(input.before));
      return application.request<Message[]>(`/messages/history?${params}`, {
        signal,
      });
    },

    /** Build the authenticated same-origin stream URL for two durable cursors. */
    streamUrl(
      channelId: number,
      afterMessage: number,
      afterRecall: number,
    ): string {
      const params = new URLSearchParams({
        channel_id: String(channelId),
        after: String(afterMessage),
        recall_after: String(afterRecall),
      });
      return `/api/messages/updates/stream?${params}`;
    },
  };
}
