import type { Application } from "@/shared/application";
import type { Message } from "@/features/messaging/types";

/** Create the HTTP boundary for loading referenced messages. */
export function createMessageLookupApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read selected message IDs within one conversation. */
    readByIds(
      channelId: number,
      ids: number[],
      signal?: AbortSignal,
    ): Promise<Message[]> {
      const query = new URLSearchParams({ channel_id: String(channelId) });
      for (const id of ids) query.append("ids", String(id));
      return application.request<Message[]>(`/messages/lookup?${query}`, {
        signal,
      });
    },
  };
}
