import type { Application } from "@/shared/application";
import type { Observation } from "./types";

/** Create the HTTP boundary for raw observations attached to a message. */
export function createMessageObservationsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read the retained event and API observations for one message. */
    read(messageId: number, signal?: AbortSignal): Promise<Observation[]> {
      return application.request<Observation[]>(
        `/messages/${messageId}/observations`,
        { signal },
      );
    },
  };
}
