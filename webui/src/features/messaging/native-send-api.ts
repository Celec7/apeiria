import type { Application } from "@/shared/application";

export interface MessageReference {
  id: number;
  channel_id: number;
  seq: number;
}

export interface NativeSendInput {
  text: string;
  reply_to?: number;
  request_id: string;
}

export interface NativeSendResult {
  status: "sent" | "failed" | "unknown";
  messages: MessageReference[];
  code: string | null;
}

/** Send one administrator text through the native outbound route. */
export function createNativeSendApi(application: Pick<Application, "request">) {
  return {
    send(
      channelId: number,
      input: NativeSendInput,
      signal?: AbortSignal,
    ): Promise<NativeSendResult> {
      return application.request<NativeSendResult>(
        `/messages/channels/${channelId}/send`,
        {
          method: "POST",
          body: JSON.stringify(input),
          signal,
        },
      );
    },
  };
}
