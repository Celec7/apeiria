import type { Application } from "@/shared/application";
import type { Conversation } from "@/features/webchat/state";

/** Describe the filters and cursor for a WebChat conversation directory. */
export interface ConversationDirectoryQuery {
  archived: boolean;
  query?: string;
  after?: string;
  limit?: number;
}

/** Describe the identity and visible fields needed to create a conversation. */
export type NewConversation = Pick<Conversation, "id" | "name" | "kind">;

/** Create the HTTP boundary for WebChat conversations. */
export function createWebChatConversationsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read a page of conversations matching the current directory filters. */
    readDirectory(
      query: ConversationDirectoryQuery,
      signal?: AbortSignal,
    ): Promise<Conversation[]> {
      const params = new URLSearchParams({
        archived: String(query.archived),
        limit: String(query.limit ?? 50),
      });
      if (query.query) params.set("query", query.query);
      if (query.after) params.set("after", query.after);
      return application.request<Conversation[]>(
        `/webchat/conversations?${params}`,
        { signal },
      );
    },

    /** Read one conversation by its stable identifier. */
    read(id: string, signal?: AbortSignal): Promise<Conversation> {
      return application.request<Conversation>(
        `/webchat/conversations/${encodeURIComponent(id)}`,
        { signal },
      );
    },

    /** Create a conversation with the caller's original identity. */
    create(
      input: NewConversation,
      signal?: AbortSignal,
    ): Promise<Conversation> {
      return application.request<Conversation>("/webchat/conversations", {
        method: "POST",
        body: JSON.stringify(input),
        signal,
      });
    },

    /** Rename a conversation. */
    rename(
      id: string,
      name: string,
      signal?: AbortSignal,
    ): Promise<Conversation> {
      return application.request<Conversation>(
        `/webchat/conversations/${encodeURIComponent(id)}`,
        { method: "PUT", body: JSON.stringify({ name }), signal },
      );
    },

    /** Archive a conversation. */
    archive(id: string, signal?: AbortSignal): Promise<Conversation> {
      return application.request<Conversation>(
        `/webchat/conversations/${encodeURIComponent(id)}`,
        { method: "DELETE", signal },
      );
    },

    /** Restore an archived conversation. */
    restore(id: string, signal?: AbortSignal): Promise<Conversation> {
      return application.request<Conversation>(
        `/webchat/conversations/${encodeURIComponent(id)}/restore`,
        { method: "POST", signal },
      );
    },
  };
}
