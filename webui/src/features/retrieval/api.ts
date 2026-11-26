import type { Application } from "@/shared/application";

/** Describe one persisted conversation available to retrieval. */
export interface RetrievalChannel {
  id: number;
  platform: string;
  bot: string;
  kind: string;
  target: string;
  parent: string;
  last_seq: number;
}

/** Describe a finite page of persisted conversations. */
export interface RetrievalChannelPage {
  items: RetrievalChannel[];
  next_after: number | null;
}

/** Report keyword and optional vector index coverage for one conversation. */
export interface EmbeddingIndexStatus {
  channel_id: number;
  embedding_enabled: boolean;
  model: string | null;
  store_ready: boolean;
  history_complete: boolean;
  source_count: number;
  indexed_count: number | null;
  pending_count: number | null;
}

/** Report the result of one bounded indexing operation. */
export interface IndexPage {
  vectors_indexed: number;
  embedding: EmbeddingIndexStatus;
}

/** Create the HTTP boundary for retrieval administration. */
export function createRetrievalApi(application: Pick<Application, "request">) {
  return {
    /** Read a page of conversations available for retrieval indexing. */
    readChannels(
      after: number | null,
      signal?: AbortSignal,
    ): Promise<RetrievalChannelPage> {
      const query = new URLSearchParams({ limit: "100" });
      if (after !== null) query.set("after", String(after));
      return application.request<RetrievalChannelPage>(
        `/retrieval/channels?${query}`,
        { signal },
      );
    },

    /** Read index coverage for one conversation. */
    readIndexStatus(
      channelId: number,
      signal?: AbortSignal,
    ): Promise<EmbeddingIndexStatus> {
      return application.request<EmbeddingIndexStatus>(
        `/retrieval/channels/${channelId}/index`,
        { signal },
      );
    },

    /** Advance indexing by one bounded page for the selected conversation. */
    indexNextPage(
      channelId: number,
      signal?: AbortSignal,
    ): Promise<IndexPage> {
      return application.request<IndexPage>(
        `/retrieval/channels/${channelId}/index?limit=32`,
        { method: "POST", signal },
      );
    },
  };
}
