import type { Application } from "@/shared/application";

/** Describe configured identities separately from the running authority snapshot. */
export interface SuperusersSnapshot {
  identities: string[];
  revision: string;
  applied: boolean;
}

/** Describe the persisted state of the single-use claim token. */
export interface ClaimStatus {
  state: string;
  expires_at: number | null;
  identity: string | null;
}

/** Describe the cleartext token returned once when an administrator issues it. */
export interface IssuedClaim {
  token: string;
  expires_at: number;
}

/** Describe a locally observed human identity available for explicit granting. */
export interface SuperuserSubject {
  platform: string;
  bot: string;
  id: string;
  name: string | null;
}

/** Create the HTTP boundary for superuser grants and claim tokens. */
export function createSuperusersApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read configured grants and whether they match the running snapshot. */
    read(signal?: AbortSignal): Promise<SuperusersSnapshot> {
      return application.request<SuperusersSnapshot>("/superusers", { signal });
    },

    /** Grant or revoke one identity against the displayed configuration revision. */
    change(
      identity: string,
      operation: "grant" | "revoke",
      expectedRevision: string,
      signal?: AbortSignal,
    ): Promise<SuperusersSnapshot> {
      return application.request<SuperusersSnapshot>("/superusers", {
        method: operation === "grant" ? "PUT" : "DELETE",
        body: JSON.stringify({
          identity,
          expected_revision: expectedRevision,
        }),
        signal,
      });
    },

    /** Read the state of the current private-message claim token. */
    readClaim(signal?: AbortSignal): Promise<ClaimStatus> {
      return application.request<ClaimStatus>("/superusers/claim", { signal });
    },

    /** Issue a new claim token and return its cleartext only once. */
    generateClaim(signal?: AbortSignal): Promise<IssuedClaim> {
      return application.request<IssuedClaim>("/superusers/claim", {
        method: "POST",
        signal,
      });
    },

    /** Revoke the current claim token without changing any granted identity. */
    revokeClaim(signal?: AbortSignal): Promise<ClaimStatus> {
      return application.request<ClaimStatus>("/superusers/claim", {
        method: "DELETE",
        signal,
      });
    },

    /** Search locally observed human identities without granting them. */
    readSubjects(query: string, signal?: AbortSignal): Promise<{ items: SuperuserSubject[] }> {
      const params = new URLSearchParams({ q: query, limit: "100" });
      return application.request<{ items: SuperuserSubject[] }>(
        `/superusers/subjects?${params}`,
        { signal },
      );
    },
  };
}
