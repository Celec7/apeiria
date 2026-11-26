import type { Application } from "@/shared/application";
import type {
  DailyObservation,
  RunInspection,
  RunMaterialChunk,
  RunObservation,
} from "@/features/agent/types";

/** Identify a retained material belonging to a model step or tool call. */
export type RunMaterialTarget =
  | {
      kind: "step";
      runId: string;
      stepId: string;
      material: "input" | "parameters" | "output";
    }
  | {
      kind: "tool";
      runId: string;
      stepId: string;
      callId: string;
      material: "review" | "arguments" | "execution" | "result";
    };

/** Create the HTTP boundary for Agent execution observations. */
export function createAgentObservationsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Match terminal failures to the exact inputs visible in a conversation. */
    readReplyFailures(
      channel: number,
      messageIds: readonly number[],
      signal?: AbortSignal,
    ): Promise<{ message_id: number; run_id: string }[]> {
      const query = new URLSearchParams({ channel_id: String(channel) });
      for (const id of messageIds) query.append("message_ids", String(id));
      return application.request(
        `/agent/observations/reply-failures?${query}`,
        {
          signal,
        },
      );
    },

    /** Read retained runs before the supplied cursor. */
    readRuns(
      before?: readonly [number, string],
      signal?: AbortSignal,
    ): Promise<RunObservation[]> {
      const query = new URLSearchParams({ limit: "50" });
      if (before) {
        query.set("before_retention_at_ms", String(before[0]));
        query.set("before_run_id", before[1]);
      }
      return application.request<RunObservation[]>(
        `/agent/observations/runs?${query}`,
        { signal },
      );
    },

    /** Read one run inspection and its next page of timeline events. */
    readInspection(
      runId: string,
      after: number | null,
      signal?: AbortSignal,
    ): Promise<RunInspection> {
      const query = new URLSearchParams({ limit: "100" });
      if (after !== null) query.set("after", String(after));
      return application.request<RunInspection>(
        `/agent/observations/runs/${encodeURIComponent(runId)}?${query}`,
        { signal },
      );
    },

    /** Read aggregate observations for the selected day range. */
    readDaily(
      fromDay?: string | null,
      toDay?: string | null,
      signal?: AbortSignal,
    ): Promise<DailyObservation[]> {
      const query = new URLSearchParams({ limit: "500" });
      if (fromDay) query.set("from_day", fromDay);
      if (toDay) query.set("to_day", toDay);
      return application.request<DailyObservation[]>(
        `/agent/observations/daily?${query}`,
        { signal },
      );
    },

    /** Read a bounded chunk from a retained run material. */
    readMaterial(
      target: RunMaterialTarget,
      offset: number,
      length: number,
      signal?: AbortSignal,
    ): Promise<RunMaterialChunk> {
      const runPath = `/agent/observations/runs/${encodeURIComponent(target.runId)}/steps/${encodeURIComponent(target.stepId)}`;
      const materialPath =
        target.kind === "step"
          ? `${runPath}/materials/${target.material}`
          : `${runPath}/tools/${encodeURIComponent(target.callId)}/materials/${target.material}`;
      const query = new URLSearchParams({
        offset: String(offset),
        length: String(length),
      });
      return application.request<RunMaterialChunk>(`${materialPath}?${query}`, {
        signal,
      });
    },
  };
}
