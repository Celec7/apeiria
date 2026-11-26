import type { Application } from "@/shared/application";

/** Describe one system check included in an administrator report. */
export interface DiagnosticCheck {
  name: string;
  status: "passed" | "warning" | "failed" | "blocked";
  detail: string;
}

/** Describe the result and time of one explicit diagnostics run. */
export interface DiagnosticReport {
  checked_at: string;
  checks: DiagnosticCheck[];
}

/** Create the HTTP boundary for application diagnostics. */
export function createDiagnosticsApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Run the read-only application checks for the administrator. */
    inspect(signal?: AbortSignal): Promise<DiagnosticReport> {
      return application.request<DiagnosticReport>("/diagnostics", { signal });
    },
  };
}
