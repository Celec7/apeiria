import type { Application } from "@/shared/application";
import type { Input, Sent, Status } from "@/features/webchat/state";

/** Describe an asynchronous native-message dispatch. */
export interface DispatchStatus {
  message_id: number;
  status: Status;
}

/** Create the HTTP boundary for WebChat sends and dispatch observations. */
export function createWebChatApi(application: Pick<Application, "request">) {
  return {
    /** Submit one persisted recovery identity to the native message path. */
    send(input: Input, signal?: AbortSignal): Promise<Sent> {
      return application.request<Sent>("/webchat/send", {
        method: "POST",
        body: JSON.stringify(input),
        signal,
      });
    },

    /** Read processing observations for the requested message IDs. */
    readDispatches(
      messageIds: number[],
      signal?: AbortSignal,
    ): Promise<DispatchStatus[]> {
      const query = new URLSearchParams();
      for (const id of messageIds) query.append("message_ids", String(id));
      return application.request<DispatchStatus[]>(
        `/webchat/dispatches?${query}`,
        { signal },
      );
    },
  };
}
