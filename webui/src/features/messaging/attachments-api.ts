import type { Application } from "@/shared/application";
import type {
  Attachment,
  AttachmentPage,
} from "@/features/messaging/types";

/** Describe filters and cursor for stored attachment records. */
export interface AttachmentDirectoryQuery {
  source: Attachment["source"];
  after?: string;
  limit?: number;
}

/** Return the authenticated content URL for a stored attachment. */
export function attachmentContentUrl(id: string): string {
  return `/api/attachments/${encodeURIComponent(id)}/content`;
}

/** Create the HTTP boundary for stored and cached attachments. */
export function createAttachmentsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read one page of stored attachment metadata. */
    readDirectory(
      query: AttachmentDirectoryQuery,
      signal?: AbortSignal,
    ): Promise<AttachmentPage> {
      const params = new URLSearchParams({
        source: query.source,
        limit: String(query.limit ?? 50),
      });
      if (query.after) params.set("after", query.after);
      return application.request<AttachmentPage>(`/attachments?${params}`, {
        signal,
      });
    },

    /** Read metadata for one stored attachment. */
    read(id: string, signal?: AbortSignal): Promise<Attachment> {
      return application.request<Attachment>(
        `/attachments/${encodeURIComponent(id)}`,
        { signal },
      );
    },

    /** Upload a new file and retain its display name. */
    upload(
      name: string,
      file: File,
      signal?: AbortSignal,
    ): Promise<Attachment> {
      const params = new URLSearchParams({ name });
      return application.request<Attachment>(`/attachments?${params}`, {
        method: "POST",
        body: file,
        signal,
      });
    },

    /** Fetch and cache media referenced by one persisted message. */
    cacheMessageMedia(
      messageId: number,
      path: number[],
      signal?: AbortSignal,
    ): Promise<Attachment> {
      return application.request<Attachment>(
        `/messages/${messageId}/attachments`,
        { method: "POST", body: JSON.stringify({ path }), signal },
      );
    },
  };
}
