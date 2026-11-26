import type { Application, Instance } from "@/shared/application";

/** Create the HTTP boundary for a restart request tied to one observed instance. */
export function createRestartApi(application: Pick<Application, "request">) {
  return {
    /** Request one restart of the supplied running instance. */
    submit(instance: Pick<Instance, "instance_id">, signal?: AbortSignal) {
      return application.request("/restart", {
        method: "POST",
        body: JSON.stringify({ instance_id: instance.instance_id }),
        signal,
      });
    },
  };
}
