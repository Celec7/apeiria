import type { Application } from "@/shared/application";

export type MaintenanceOwner = "extensions";
export type MaintenanceOwnerStatus = "clear" | "attention" | "unknown";

export interface MaintenanceOwnerAttention {
  owner: MaintenanceOwner;
  status: MaintenanceOwnerStatus;
  count: number | null;
}

const owners: MaintenanceOwner[] = ["extensions"];

/** Reject malformed summaries so they cannot appear as an empty attention list. */
function isOwnerAttentionList(
  value: unknown,
): value is MaintenanceOwnerAttention[] {
  if (!Array.isArray(value) || value.length !== owners.length) return false;
  const seen = new Set<MaintenanceOwner>();
  return value.every((item: unknown) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return false;
    const candidate = item as Record<string, unknown>;
    if (
      !owners.includes(candidate.owner as MaintenanceOwner) ||
      seen.has(candidate.owner as MaintenanceOwner)
    )
      return false;
    const owner = candidate.owner as MaintenanceOwner;
    const status = candidate.status;
    const count = candidate.count;
    if (
      status === "unknown"
        ? count !== null
        : typeof count !== "number" ||
          !Number.isInteger(count) ||
          count < 0 ||
          (status === "clear"
            ? count !== 0
            : status !== "attention" || count === 0)
    )
      return false;
    seen.add(owner);
    return true;
  });
}

/** Read concise cross-owner attention from the maintenance summary endpoint. */
export function createMaintenanceApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read owner status without loading operation identities or detail records. */
    readAttention(signal?: AbortSignal): Promise<MaintenanceOwnerAttention[]> {
      return application
        .request<unknown>("/maintenance/attention", { signal })
        .then((value) => {
          if (!isOwnerAttentionList(value))
            throw new Error("Maintenance attention response is invalid.");
          return value;
        });
    },
  };
}
