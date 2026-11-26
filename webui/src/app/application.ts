import { ref } from "vue";
import { request, HttpError } from "@/shared/http";
import type { Account, Application, Instance } from "@/shared/application";

/** Own one app's authentication and instance observations without persisting credentials. */
export function createApplication(): Application {
  const account = ref<Account | null>();
  const instance = ref<Instance>();
  const error = ref("");
  const sessionNotice = ref("");
  const lifetime = new AbortController();
  let generation = 0;
  let restoring: Promise<void> | undefined;
  function expire(notice = "") {
    sessionNotice.value = notice;
    generation++;
    account.value = null;
    instance.value = undefined;
  }
  async function send<T>(path: string, options?: RequestInit): Promise<T> {
    const current = generation;
    try {
      return await request<T>(path, options);
    } catch (failure) {
      if (
        current === generation &&
        failure instanceof HttpError &&
        failure.status === 401
      )
        expire();
      throw failure;
    }
  }
  async function restore() {
    if (restoring) return restoring;
    const current = generation;
    error.value = "";
    restoring = (async () => {
      try {
        const value = await request<Account>("/auth/session", {
          signal: lifetime.signal,
        });
        if (current === generation && !lifetime.signal.aborted)
          account.value = value;
      } catch (failure) {
        if (lifetime.signal.aborted || current !== generation) return;
        if (
          current === generation &&
          failure instanceof HttpError &&
          failure.status === 401
        )
          expire();
        else
          error.value =
            failure instanceof Error ? failure.message : "登录状态无法确认";
      }
    })();
    try {
      await restoring;
    } finally {
      restoring = undefined;
    }
  }
  async function login(
    username: string,
    password: string,
    signal: AbortSignal,
  ) {
    const current = generation;
    await request("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
      signal,
    });
    if (!signal.aborted && current === generation) account.value = { username };
  }
  /** Confirm the current browser session through the app's auth boundary. */
  async function confirmSession(signal?: AbortSignal) {
    return send<Account>("/auth/session", { signal });
  }
  async function logout() {
    await send("/auth/logout", { method: "POST" });
    expire();
  }
  async function refresh(signal?: AbortSignal) {
    const current = generation;
    const value = await send<Instance>("/status", { signal });
    if (current === generation && !signal?.aborted && !lifetime.signal.aborted)
      instance.value = value;
    return value;
  }
  function dispose() {
    lifetime.abort();
    expire();
  }
  return {
    account,
    instance,
    error,
    sessionNotice,
    restore,
    confirmSession,
    login,
    logout,
    refresh,
    expire,
    request: send,
    dispose,
  };
}
