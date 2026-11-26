import type { Application } from "@/shared/application";

/** Describe one retained application log entry and its stable cursor. */
export interface LogEntry {
  cursor: string;
  timestamp: number;
  level: string;
  source: string;
  text: string;
  truncated: boolean;
}

/** Describe one finite page of filtered log history. */
export interface LogPage {
  entries: LogEntry[];
  cursor: string | null;
  tail: string | null;
  more: boolean;
  gap: boolean;
  failed_writes: number;
  error: string | null;
}

/** Describe filters shared by history reads and live log subscriptions. */
export interface LogFilter {
  query: string;
  level: string;
  source: string;
  start?: string;
  end?: string;
}

function filterParams(filter: LogFilter, before?: string): URLSearchParams {
  const params = new URLSearchParams({
    level: filter.level,
    query: filter.query,
    source: filter.source,
  });
  if (filter.start) params.set("start", filter.start);
  if (filter.end) params.set("end", filter.end);
  if (before) params.set("before", before);
  return params;
}

/** Create the HTTP and stream endpoint boundary for application logs. */
export function createLogsApi(application: Pick<Application, "request">) {
  return {
    /** Read one page using the filters currently applied by the administrator. */
    readPage(
      filter: LogFilter,
      before?: string,
      signal?: AbortSignal,
    ): Promise<LogPage> {
      const query = filterParams(filter, before);
      return application.request<LogPage>(`/logs?${query}`, { signal });
    },

    /** Build the live stream URL from the same filters and current tail cursor. */
    streamUrl(filter: LogFilter, after: string): string {
      const query = filterParams(filter);
      query.set("after", after);
      return `/api/logs/stream?${query}`;
    },
  };
}
