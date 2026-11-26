import { ref } from "vue";
import { HttpError } from "@/shared/http";
import type { Application, Instance } from "@/shared/application";
import { createRestartApi } from "./restart-api";
import type { Restart } from "@/shared/restart";
const key = "apeiria.restart";

/** Submit once against a known instance and confirm only a different running instance. */
export function createRestart(
  app: Application,
  storage: Storage = sessionStorage,
): Restart {
  const restartApi = createRestartApi(app);
  const pending = ref<string>();
  const busy = ref(false);
  const message = ref("");
  const confirmed = ref<{ source: string; current: string }>();
  const reviewRequested = ref(0);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let controller = new AbortController();
  let generation = 0;
  let disposed = false;
  try {
    pending.value = storage.getItem(key) || undefined;
  } catch {
    /* Observation also works without browser storage. */
  }
  function retain(id?: string) {
    pending.value = id;
    try {
      if (id) storage.setItem(key, id);
      else storage.removeItem(key);
    } catch {
      /* Do not retry a restart because storage is unavailable. */
    }
  }
  function stop() {
    generation++;
    clearTimeout(timer);
    controller.abort();
    controller = new AbortController();
  }
  async function observe(attempt = 0) {
    if (!pending.value || disposed || !app.account.value) return;
    const current = generation;
    try {
      const instance = await app.refresh(controller.signal);
      if (current !== generation || disposed) return;
      if (instance.instance_id !== pending.value) {
        confirmed.value = {
          source: pending.value!,
          current: instance.instance_id,
        };
        retain();
        message.value = "应用已重启，已确认新实例。";
        return;
      }
      message.value = instance.restart_requested
        ? "正在等待应用重新启动…"
        : "仍是原实例，重启结果尚未确认。";
    } catch {
      if (current !== generation || disposed) return;
      message.value = "暂时无法连接，正在等待应用重新启动…";
    }
    if (attempt < 19 && app.account.value && pending.value)
      timer = setTimeout(() => {
        void observe(attempt + 1);
      }, 3000);
    else if (pending.value)
      message.value = "尚未确认新实例。可以重新检查，请勿重复发起重启。";
  }
  async function submit(instance: Instance) {
    if (busy.value || pending.value || !instance.restart_available) return;
    stop();
    retain(instance.instance_id);
    busy.value = true;
    message.value = "正在请求重启…";
    try {
      await restartApi.submit(instance, controller.signal);
    } catch (error) {
      if (disposed) return;
      if (
        error instanceof HttpError &&
        error.status >= 400 &&
        error.status < 500
      ) {
        retain();
        message.value = error.message;
        return;
      }
      message.value = "重启请求结果未确认，正在检查实例。";
    } finally {
      busy.value = false;
    }
    await observe();
  }
  /** Observe a restart already requested by the update owner without another POST. */
  function track(source: string) {
    if (disposed || busy.value || (pending.value && pending.value !== source))
      return false;
    if (
      pending.value === source ||
      (confirmed.value?.source === source &&
        confirmed.value.current === app.instance.value?.instance_id)
    )
      return true;
    stop();
    retain(source);
    void observe();
    return true;
  }
  function check() {
    stop();
    void observe();
  }
  function requestReview() {
    reviewRequested.value++;
  }
  function dispose() {
    disposed = true;
    stop();
  }
  return {
    pending,
    busy,
    message,
    confirmed,
    reviewRequested,
    requestReview,
    submit,
    track,
    check,
    stop,
    dispose,
  };
}
