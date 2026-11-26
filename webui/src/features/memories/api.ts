import type { Application } from "@/shared/application";

/** Identify a source message retained as evidence for a memory. */
export interface MemoryEvidence {
  reference: { id: number; channel_id: number; seq: number };
  excerpt: string;
}

/** Identify the person or group responsible for one memory assertion. */
export interface MemorySubject {
  platform: string;
  bot: string;
  id: string;
  kind: "person" | "group";
}

/** Describe one detached memory item returned by the administration API. */
export interface Memory {
  id: string;
  subject: MemorySubject;
  speaker: MemorySubject | null;
  attribution: "direct" | "hearsay";
  assertion: string;
  scope: "personal" | "conversation";
  channel_id: number | null;
  audience: "conversation" | "groups" | "private";
  asserted_at_ms: number;
  valid_from_ms: number;
  valid_until_ms: number | null;
  recorded_at_ms: number;
  currency: "current" | "superseded" | "retracted";
  access: "active" | "archived";
  lifecycle: "present" | "erased";
  supersedes_id: string | null;
  created_at_ms: number;
  updated_at_ms: number;
  evidence: MemoryEvidence[];
  historical: boolean;
}

/** Describe one finite page of saved memories. */
export interface MemoryPage {
  items: Memory[];
  next_after: string | null;
}

/** Create the HTTP boundary for memory administration. */
export function createMemoriesApi(application: Pick<Application, "request">) {
  return {
    /** Read one page of saved memories after the supplied cursor. */
    readPage(after: string | null, signal?: AbortSignal): Promise<MemoryPage> {
      const query = new URLSearchParams({ limit: "50" });
      if (after) query.set("after", after);
      return application.request<MemoryPage>(`/memories?${query}`, { signal });
    },

    /** Erase one memory under administrator authority. */
    erase(id: string, signal?: AbortSignal): Promise<void> {
      return application.request(`/memories/${id}`, {
        method: "DELETE",
        signal,
      });
    },
  };
}
