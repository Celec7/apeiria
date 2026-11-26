import { expect, it, vi } from "vitest";
import { waitForJob } from "./jobs";
import type { JobView } from "./types";

function job(status: JobView["status"]): JobView {
  return { id: "job-1", status } as JobView;
}

it("reads until a job leaves the running state", async () => {
  const readJob = vi
    .fn()
    .mockResolvedValueOnce(job("running"))
    .mockResolvedValueOnce(job("succeeded"));
  const result = await waitForJob(
    { readJob },
    "job-1",
    new AbortController().signal,
    {
      interval: 0,
    },
  );

  expect(result.status).toBe("succeeded");
  expect(readJob).toHaveBeenCalledTimes(2);
});

it("returns the last observation when the attempt budget ends", async () => {
  const readJob = vi.fn(async () => job("running"));
  const result = await waitForJob(
    { readJob },
    "job-1",
    new AbortController().signal,
    {
      attempts: 2,
      interval: 0,
    },
  );

  expect(result.status).toBe("running");
  expect(readJob).toHaveBeenCalledTimes(2);
});
