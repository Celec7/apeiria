import type { JobView } from "./types";

/** Read one admitted extension job until it settles or its attempt budget ends. */
export interface JobReader {
  readJob(id: string, signal?: AbortSignal): Promise<JobView>;
}

/** Bound one job wait without assuming how long a package operation takes. */
export interface JobWaitOptions {
  attempts?: number;
  interval?: number;
}

/**
 * Read one admitted job until it leaves the running state.
 *
 * Returning the last observation lets each caller keep its own terminal message
 * without duplicating the polling contract.
 */
export async function waitForJob(
  api: JobReader,
  id: string,
  signal: AbortSignal,
  { attempts = 300, interval = 100 }: JobWaitOptions = {},
): Promise<JobView> {
  let job = await api.readJob(id, signal);
  for (
    let attempt = 1;
    job.status === "running" && attempt < attempts;
    attempt++
  ) {
    await new Promise<void>((resolve) => setTimeout(resolve, interval));
    job = await api.readJob(id, signal);
  }
  return job;
}
