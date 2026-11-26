import type { Application } from "@/shared/application";
import type {
  CallDetail,
  CallPage,
  CallStatus,
  DailyPage,
} from "@/features/models/history";

export interface CallHistoryQuery {
  startDay?: string;
  endDay?: string;
  supplier?: string;
  status?: CallStatus | "";
  limit: number;
  before?: { startedAtMs: number; id: string };
}

export interface DailyHistoryQuery {
  startDay: string;
  endDay: string;
  supplier?: string;
  status?: CallStatus | "";
  limit: number;
  offset: number;
}

/** Create the HTTP boundary for model call history and daily costs. */
export function createModelsHistoryApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read a filtered page of model calls. */
    readCalls(query: CallHistoryQuery, signal?: AbortSignal): Promise<CallPage> {
      const params = new URLSearchParams();
      if (query.startDay) {
        const after = Date.parse(`${query.startDay}T00:00:00.000Z`);
        if (Number.isFinite(after)) params.set("started_after_ms", String(after));
      }
      if (query.endDay) {
        const before = Date.parse(`${query.endDay}T23:59:59.999Z`);
        if (Number.isFinite(before))
          params.set("started_before_ms", String(before));
      }
      if (query.supplier) params.set("supplier", query.supplier);
      if (query.status) params.set("status", query.status);
      params.set("limit", String(query.limit));
      if (query.before) {
        params.set("before_started_at_ms", String(query.before.startedAtMs));
        params.set("before_id", query.before.id);
      }
      return application.request<CallPage>(`/models/history?${params}`, {
        signal,
      });
    },

    /** Read a filtered page of daily model costs. */
    readDaily(query: DailyHistoryQuery, signal?: AbortSignal): Promise<DailyPage> {
      const params = new URLSearchParams({
        start_day: query.startDay,
        end_day: query.endDay,
        limit: String(query.limit),
        offset: String(query.offset),
      });
      if (query.supplier) params.set("supplier", query.supplier);
      if (query.status) params.set("status", query.status);
      return application.request<DailyPage>(`/models/costs?${params}`, {
        signal,
      });
    },

    /** Read details for one exact model call. */
    readCall(id: string, signal?: AbortSignal): Promise<CallDetail> {
      return application.request<CallDetail>(
        `/models/history/${encodeURIComponent(id)}`,
        { signal },
      );
    },
  };
}
