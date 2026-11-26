import { ref, onScopeDispose } from "vue";
import type { Application } from "@/shared/application";
import { createMessageHistoryApi } from "./history-api";
import type { Message, Recall } from "./types";

/** Read bounded pages and resume each durable stream cursor independently. */
export function useHistory(
  app: Application,
  channel: number,
  {
    quietReconnect = false,
    appendOlder = false,
  }: { quietReconnect?: boolean; appendOlder?: boolean } = {},
) {
  const historyApi = createMessageHistoryApi(app);
  const messages = ref<Message[]>([]),
    busy = ref(false),
    error = ref("");
  const query = ref(""),
    appliedQuery = ref(""),
    mode = ref<"latest" | "older" | "search">("latest");
  const connection = ref("尚未读取"),
    more = ref(false);
  const newerPages = ref<{ messages: Message[]; more: boolean }[]>([]);
  let controller = new AbortController(),
    generation = 0,
    alive = true;
  let source: EventSource | undefined;
  let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
  let messageCursor = 0,
    recallCursor = 0;
  function stop() {
    source?.close();
    source = undefined;
    if (reconnectTimer) clearTimeout(reconnectTimer);
    reconnectTimer = undefined;
  }
  function follow() {
    stop();
    if (!alive || mode.value !== "latest") return;
    const current = generation;
    const stream = new EventSource(
      historyApi.streamUrl(channel, messageCursor, recallCursor),
    );
    source = stream;
    connection.value = quietReconnect ? "" : "连接中";
    const active = () => alive && generation === current && source === stream;
    stream.onopen = () => {
      if (!active()) return;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      reconnectTimer = undefined;
      if (quietReconnect) {
        connection.value = "";
        if (error.value === "实时连接暂时不可用，请重新读取最新记录。")
          error.value = "";
      } else connection.value = "实时跟随";
    };
    stream.addEventListener("message", (event) => {
      if (!active()) return;
      try {
        const value = JSON.parse((event as MessageEvent).data) as Message;
        if (value.channel_id !== channel || !Number.isSafeInteger(value.id))
          throw new Error("消息范围或游标无效");
        messageCursor = Math.max(messageCursor, value.id);
        const existing = messages.value.find((item) => item.id === value.id);
        const next = {
          ...value,
          recalled: value.recalled || !!existing?.recalled,
        };
        messages.value = [
          ...messages.value.filter((item) => item.id !== value.id),
          next,
        ]
          .sort((a, b) => a.id - b.id)
          .slice(-50);
        more.value ||= messages.value.length === 50;
      } catch {
        fail("消息流无法解析，请重新读取最新记录。");
      }
    });
    stream.addEventListener("recall", (event) => {
      if (!active()) return;
      try {
        const value = JSON.parse((event as MessageEvent).data) as Recall;
        if (value.channel_id !== channel || !Number.isSafeInteger(value.id))
          throw new Error("撤回范围或游标无效");
        recallCursor = Math.max(recallCursor, value.id);
        messages.value = messages.value.map((item) =>
          item.external_id === value.external_id
            ? { ...item, recalled: true }
            : item,
        );
      } catch {
        fail("撤回观察无法解析，请重新读取最新记录。");
      }
    });
    stream.addEventListener("session", () => {
      if (active()) {
        stop();
        app.expire();
      }
    });
    stream.onerror = (event) => {
      if (!active()) return;
      if (event instanceof MessageEvent) {
        let detail = "消息流不可用，请重新读取最新记录。";
        try {
          detail = JSON.parse(event.data).detail || detail;
        } catch {
          /* A malformed error is still a stopped stream. */
        }
        fail(detail);
      } else {
        if (quietReconnect) {
          if (reconnectTimer) clearTimeout(reconnectTimer);
          reconnectTimer = setTimeout(() => {
            if (!active() || stream.readyState !== EventSource.CONNECTING)
              return;
            connection.value = "连接中断";
            error.value = "实时连接暂时不可用，请重新读取最新记录。";
          }, 15000);
        } else connection.value = "正在重新连接并补读";
        void app.confirmSession(controller.signal).catch(() => {});
        if (stream.readyState === 2) fail("补读已停止，请重新读取最新记录。");
      }
    };
  }
  function fail(detail: string) {
    stop();
    connection.value = "实时读取已停止";
    error.value = detail;
  }
  async function read(older = false, latest = false) {
    if (!alive || busy.value) return;
    stop();
    controller.abort();
    controller = new AbortController();
    const current = ++generation;
    const filter = older ? appliedQuery.value : latest ? "" : query.value;
    const before = older ? messages.value[0]?.id : undefined;
    if (older && !before) return;
    busy.value = true;
    error.value = "";
    connection.value = "读取中";
    try {
      const page = await historyApi.read(
        {
          channelId: channel,
          limit: 50,
          ...(filter ? { query: filter } : {}),
          ...(before ? { before } : {}),
        },
        controller.signal,
      );
      if (!alive || generation !== current) return;
      if (
        page.some(
          (item) =>
            item.channel_id !== channel || !Number.isSafeInteger(item.id),
        )
      )
        throw new Error("历史消息范围或游标无效");
      if (older && !page.length) {
        more.value = false;
        connection.value = "已到最早记录";
        mode.value = filter ? "search" : "older";
        return;
      }
      if (older && !appendOlder) {
        newerPages.value = [
          ...newerPages.value,
          { messages: messages.value, more: more.value },
        ].slice(-10);
      } else if (!older) newerPages.value = [];
      if (older && appendOlder) {
        const seen = new Set(page.map((item) => item.id));
        messages.value = [
          ...page,
          ...messages.value.filter((item) => !seen.has(item.id)),
        ].slice(0, 150);
      } else messages.value = page;
      more.value = page.length === 50;
      appliedQuery.value = filter;
      mode.value = filter ? "search" : older ? "older" : "latest";
      if (latest) query.value = "";
      if (mode.value === "latest") {
        messageCursor = page.at(-1)?.id || 0;
        recallCursor = 0;
        follow();
      } else
        connection.value = filter
          ? "搜索结果 · 实时追加已暂停"
          : "历史记录 · 实时追加已暂停";
    } catch (failure) {
      if (alive && generation === current && !controller.signal.aborted)
        fail(failure instanceof Error ? failure.message : "消息无法读取");
    } finally {
      if (alive && generation === current) busy.value = false;
    }
  }
  function newer() {
    const page = newerPages.value.at(-1);
    if (!page || busy.value) return;
    newerPages.value = newerPages.value.slice(0, -1);
    messages.value = page.messages;
    more.value = page.more;
    mode.value = appliedQuery.value ? "search" : "older";
    connection.value = appliedQuery.value
      ? "搜索结果 · 实时追加已暂停"
      : "历史记录 · 实时追加已暂停";
  }
  onScopeDispose(() => {
    alive = false;
    generation++;
    controller.abort();
    stop();
  });
  return {
    messages,
    busy,
    error,
    query,
    appliedQuery,
    mode,
    connection,
    more,
    newerPages,
    newer,
    read,
  };
}
