import { ref } from "vue";
import type { Application } from "@/shared/application";
export interface Entry {
  id: number;
  created_at: number;
  stream: "stdout" | "stderr" | "state";
  text: string;
}
/** Read one owner's retained facts and bounded journal without owning its work. */
export function createOperationFeed<T extends { id: string }>(
  app: Application,
  endpoint: string | (() => string),
  id: string | (() => string),
  changed: (value: T) => void,
) {
  const endpointValue = () =>
    typeof endpoint === "function" ? endpoint() : endpoint;
  const operation = ref<T>(),
    entries = ref<Entry[]>([]),
    history = ref<Entry[]>([]),
    busy = ref(false),
    reading = ref(false),
    error = ref(""),
    logError = ref(""),
    connection = ref("尚未连接"),
    canAdvance = ref(false);
  const lifetime = new AbortController();
  let source: EventSource | undefined,
    generation = 0,
    cursor = 0,
    historyCursor = 0;
  function stop() {
    source?.close();
    source = undefined;
    generation++;
  }
  function adopt(value: T) {
    if (!value || value.id !== (typeof id === "function" ? id() : id))
      throw new Error("操作标识不匹配，请保留原标识核对。");
    operation.value = value;
    changed(value);
  }
  function validEntries(values: Entry[]) {
    if (
      !Array.isArray(values) ||
      values.some(
        (entry) =>
          !Number.isSafeInteger(entry.id) ||
          entry.id <= 0 ||
          typeof entry.text !== "string",
      )
    )
      throw new Error("日志游标或内容无法读取，请通过终端核对。");
  }
  function follow() {
    if (lifetime.signal.aborted) return;
    stop();
    const own = generation,
      stream = new EventSource(`/api${endpointValue()}/stream?after=${cursor}`);
    source = stream;
    connection.value = "连接中";
    const active = () =>
      !lifetime.signal.aborted && own === generation && source === stream;
    stream.onopen = () => {
      if (active()) connection.value = "正在跟随";
    };
    function receive(name: string, handler: (value: unknown) => void) {
      stream.addEventListener(name, (event) => {
        if (!active()) return;
        try {
          handler(JSON.parse((event as MessageEvent).data));
        } catch (failure) {
          stop();
          connection.value = "进度读取已停止";
          logError.value =
            failure instanceof Error
              ? failure.message
              : "进度不可读取，请重新读取状态。";
        }
      });
    }
    receive("operation", (value) => adopt(value as T));
    receive("log", (value) => {
      const entry = value as Entry;
      validEntries([entry]);
      if (entry.id <= cursor) return;
      cursor = entry.id;
      entries.value = [...entries.value, entry].slice(-200);
    });
    receive("end", () => {
      connection.value = "已读至当前结果";
      stop();
    });
    stream.addEventListener("session", () => {
      if (active()) {
        stop();
        app.expire();
      }
    });
    stream.onerror = async (event) => {
      if (!active()) return;
      if (event instanceof MessageEvent && typeof event.data === "string") {
        stop();
        connection.value = "进度读取已停止";
        try {
          logError.value =
            JSON.parse(event.data).detail || "进度不可用，请重新读取状态。";
        } catch {
          logError.value = "进度不可用，请重新读取状态。";
        }
        return;
      }
      connection.value = "正在重新连接并补读";
      try {
        await app.confirmSession(lifetime.signal);
      } catch {
        /* Session expiry belongs to the application. */
      }
      if (active() && stream.readyState === 2) {
        stop();
        connection.value = "进度读取已停止";
        logError.value = "无法继续跟随，请重新读取状态。";
      }
    };
  }
  async function read() {
    if (busy.value || lifetime.signal.aborted) return false;
    busy.value = true;
    error.value = "";
    logError.value = "";
    stop();
    const own = generation;
    try {
      const value = await app.request<T>(endpointValue(), {
        signal: lifetime.signal,
      });
      if (lifetime.signal.aborted || own !== generation) return false;
      adopt(value);
      follow();
      return true;
    } catch (failure) {
      if (!lifetime.signal.aborted && own === generation)
        error.value =
          failure instanceof Error ? failure.message : "操作记录无法读取";
      return false;
    } finally {
      if (!lifetime.signal.aborted) busy.value = false;
    }
  }
  async function readHistory(reset = false) {
    if (reading.value || lifetime.signal.aborted) return;
    reading.value = true;
    logError.value = "";
    const after = reset ? 0 : historyCursor;
    try {
      const values = await app.request<Entry[]>(
        `${endpointValue()}/logs?after=${after}`,
        { signal: lifetime.signal },
      );
      if (lifetime.signal.aborted) return;
      validEntries(values);
      if (
        values.some(
          (entry, index) => entry.id <= (index ? values[index - 1]!.id : after),
        )
      )
        throw new Error("日志游标未向前推进，请重新读取。");
      history.value = values;
      historyCursor = values.at(-1)?.id ?? after;
      canAdvance.value = values.length === 100;
    } catch (failure) {
      if (!lifetime.signal.aborted)
        logError.value =
          failure instanceof Error ? failure.message : "日志无法读取";
    } finally {
      if (!lifetime.signal.aborted) reading.value = false;
    }
  }
  function dispose() {
    lifetime.abort();
    stop();
  }
  return {
    operation,
    entries,
    history,
    busy,
    reading,
    error,
    logError,
    connection,
    canAdvance,
    lifetime,
    read,
    readHistory,
    dispose,
    suspend: stop,
    accept(value: T) {
      if (!lifetime.signal.aborted) {
        adopt(value);
        follow();
      }
    },
  };
}
export type OperationFeed = ReturnType<typeof createOperationFeed>;
