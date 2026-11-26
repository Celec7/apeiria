import { inject, reactive, ref, type InjectionKey } from "vue";
import type { Application } from "@/shared/application";
import { createWebChatApi } from "@/features/webchat/api";
import type { Attachment, Message } from "@/features/messaging/public";
export interface Conversation {
  id: string;
  name: string;
  kind: "private" | "group";
  channel_id: number;
  archived: boolean;
}
export interface Input {
  conversation_id: string;
  request_id: string;
  text: string;
  attachments: string[];
  reply_to: number | null;
  to_me: boolean;
}
export interface Draft {
  text: string;
  attachments: Attachment[];
  reply_to: number | null;
  to_me: boolean;
}
export type Status = "recorded" | "dispatching" | "processed" | "unknown";
export interface Sent {
  message: Omit<Message, "content">;
  status: Status;
}
export const statuses: Record<Status, string> = {
  recorded: "已记录，等待处理",
  dispatching: "消息处理中",
  processed: "处理完成",
  unknown: "处理结果未确认，请核对历史与日志",
};
const storageKey = "apeiria.webchat.pending.v1";
const fresh = (): Draft => ({
  text: "",
  attachments: [],
  reply_to: null,
  to_me: false,
});
function valid(value: unknown): value is Input {
  if (!value || typeof value !== "object") return false;
  const row = value as Record<string, unknown>;
  return (
    Object.keys(row).sort().join(",") ===
      "attachments,conversation_id,reply_to,request_id,text,to_me" &&
    typeof row.conversation_id === "string" &&
    /^[a-zA-Z0-9_-]{1,128}$/.test(row.conversation_id) &&
    row.conversation_id !== "webchat" &&
    typeof row.request_id === "string" &&
    /^[a-f\d]{8}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{12}$/i.test(
      row.request_id,
    ) &&
    typeof row.text === "string" &&
    row.text.length <= 65536 &&
    Array.isArray(row.attachments) &&
    row.attachments.length <= 10 &&
    row.attachments.every(
      (value) => typeof value === "string" && /^[a-f\d]{32}$/.test(value),
    ) &&
    (row.reply_to === null ||
      (typeof row.reply_to === "number" &&
        Number.isSafeInteger(row.reply_to) &&
        row.reply_to > 0)) &&
    typeof row.to_me === "boolean" &&
    (!!row.text || row.attachments.length > 0)
  );
}
/** Own tab-local drafts separately from explicitly submitted recovery identities. */
export function createChatState(
  app: Application,
  storage: Storage = sessionStorage,
) {
  const webchatApi = createWebChatApi(app);
  const drafts = reactive(new Map<string, Draft>());
  const pending = ref<Input>(),
    invalid = ref(false),
    busy = ref(false),
    error = ref("");
  const accepted = ref<Sent>();
  let controller = new AbortController(),
    generation = 0;
  try {
    const raw = storage.getItem(storageKey);
    if (raw !== null) {
      const value: unknown = JSON.parse(raw);
      if (valid(value)) pending.value = value;
      else invalid.value = true;
    }
  } catch {
    invalid.value = true;
    error.value = "无法读取待核对请求，请检查标签页存储。";
  }
  function draft(id: string): Draft {
    if (!drafts.has(id)) drafts.set(id, fresh());
    return drafts.get(id)!;
  }
  /** Drop confirmed-unavailable files from unsubmitted drafts only. */
  function removeAttachment(id: string) {
    for (const value of drafts.values())
      value.attachments = value.attachments.filter((file) => file.id !== id);
  }
  function clearDrafts() {
    drafts.clear();
  }
  function stop() {
    generation++;
    controller.abort();
    controller = new AbortController();
    busy.value = false;
    clearDrafts();
    accepted.value = undefined;
  }
  async function submit(conversation: Conversation) {
    if (busy.value || pending.value || invalid.value || conversation.archived)
      return false;
    const current = draft(conversation.id);
    const value: Input = {
      conversation_id: conversation.id,
      request_id: crypto.randomUUID(),
      text: current.text,
      attachments: current.attachments.map((file) => file.id),
      reply_to: current.reply_to,
      to_me: conversation.kind === "group" && current.to_me,
    };
    if (!valid(value)) {
      error.value = "请填写正文或选择附件，并检查引用。";
      return false;
    }
    try {
      storage.setItem(storageKey, JSON.stringify(value));
    } catch {
      error.value = "无法保存待核对请求，消息尚未提交。";
      return false;
    }
    pending.value = value;
    drafts.set(conversation.id, fresh());
    accepted.value = undefined;
    return retry();
  }
  async function retry() {
    if (busy.value || !pending.value || invalid.value) return false;
    const value = JSON.parse(JSON.stringify(pending.value)) as Input;
    const current = generation;
    busy.value = true;
    error.value = "";
    try {
      const result = await webchatApi.send(value, controller.signal);
      if (current !== generation || controller.signal.aborted) return false;
      accepted.value = result;
      // Keep the identity until its persistent copy has been removed successfully.
      storage.removeItem(storageKey);
      pending.value = undefined;
      return true;
    } catch (failure) {
      if (current === generation && !controller.signal.aborted)
        error.value =
          failure instanceof Error ? failure.message : "接纳结果未确认";
      return false;
    } finally {
      if (current === generation) busy.value = false;
    }
  }
  function abandon() {
    if (busy.value) return false;
    try {
      storage.removeItem(storageKey);
    } catch {
      error.value = "无法清除本地待核对请求。";
      return false;
    }
    pending.value = undefined;
    invalid.value = false;
    error.value = "";
    accepted.value = undefined;
    return true;
  }
  return {
    draft,
    pending,
    invalid,
    busy,
    error,
    accepted,
    submit,
    retry,
    abandon,
    stop,
    clearDrafts,
    removeAttachment,
  };
}
export type ChatState = ReturnType<typeof createChatState>;
export const chatKey: InjectionKey<ChatState> = Symbol("webchat");
export function useChatState() {
  const value = inject(chatKey);
  if (!value) throw new Error("WebChat state missing");
  return value;
}
