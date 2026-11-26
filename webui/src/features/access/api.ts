import type { Application } from "@/shared/application";
import type { Decision, Policy, Rule, Scope, Subject } from "@/features/access/types";

/** Describe a policy update against the revision currently shown to the user. */
export interface PolicyUpdate {
  paused: string[];
  rules: Rule[];
  expected_revision: number;
}

/** Describe filters for searching locally observed subjects. */
export interface SubjectQuery {
  kind: "user" | "channel";
  query: string;
  platform?: string;
  bot?: string;
}

/** Describe a page of locally observed subjects. */
export interface SubjectPage {
  items: Subject[];
  more: boolean;
}

/** Create the HTTP boundary for access policy and subject queries. */
export function createAccessApi(application: Pick<Application, "request">) {
  return {
    /** Read the current policy revision and rules. */
    readPolicy(signal?: AbortSignal): Promise<Policy> {
      return application.request<Policy>("/access", { signal });
    },

    /** Save policy data against the revision used to edit it. */
    savePolicy(update: PolicyUpdate, signal?: AbortSignal): Promise<Policy> {
      return application.request<Policy>("/access", {
        method: "PUT",
        body: JSON.stringify(update),
        signal,
      });
    },

    /** Preview one plugin decision against the current policy. */
    preview(
      plugin: string,
      context: Scope,
      signal?: AbortSignal,
    ): Promise<Decision> {
      return application.request<Decision>("/access/preview", {
        method: "POST",
        body: JSON.stringify({ plugin, context }),
        signal,
      });
    },

    /** Search locally observed users or conversations. */
    readSubjects(
      query: SubjectQuery,
      signal?: AbortSignal,
    ): Promise<SubjectPage> {
      const params = new URLSearchParams({ kind: query.kind, q: query.query });
      if (query.platform) params.set("platform", query.platform);
      if (query.bot) params.set("bot", query.bot);
      return application.request<SubjectPage>(`/access/subjects?${params}`, {
        signal,
      });
    },
  };
}
