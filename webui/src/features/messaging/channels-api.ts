import type { Application } from "@/shared/application";
import type { Channel, Kind } from "@/features/messaging/types";

/** Describe filters and cursor for a page of known conversations. */
export interface ChannelDirectoryQuery {
  platform?: string;
  bot?: string;
  kind?: Kind;
  target?: string;
  parent?: string;
  limit?: number;
  after?: number;
}

/** Create the HTTP boundary for the Messaging channel directory. */
export function createMessagingChannelsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read a filtered page of existing conversations. */
    readDirectory(
      query: ChannelDirectoryQuery,
      signal?: AbortSignal,
    ): Promise<Channel[]> {
      const params = new URLSearchParams();
      for (const key of ["platform", "bot", "kind", "target", "parent"] as const) {
        const value = query[key];
        if (value !== undefined) params.set(key, value);
      }
      params.set("limit", String(query.limit ?? 50));
      if (query.after !== undefined) params.set("after", String(query.after));
      return application.request<Channel[]>(`/messages/channels?${params}`, {
        signal,
      });
    },

    /** Read one conversation's directory record by its numeric ID. */
    read(id: number, signal?: AbortSignal): Promise<Channel> {
      return application.request<Channel>(`/messages/channels/${id}`, {
        signal,
      });
    },
  };
}
