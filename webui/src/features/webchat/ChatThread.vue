<script setup lang="ts">
import { computed, nextTick, onMounted, onScopeDispose, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import { createAgentObservationsApi } from "@/features/agent/public";
import { useApplication } from "@/shared/application";
import { formatNumber } from "@/shared/lib/format";
import { createWebChatApi } from "@/features/webchat/api";
import {
  createAttachmentsApi,
  createMessageLookupApi,
  identity,
  MessageTimeline,
  referenceText,
  useHistory,
  type Attachment,
  type Message,
} from "@/features/messaging/public";
import {
  useChatState,
  statuses,
  type Conversation,
  type Status,
} from "./state";
import AttachmentPicker from "./AttachmentPicker.vue";
import { Chip } from "@/components/yam3x/chips";
import { Button } from "@/components/yam3x/button";
import { IconButton } from "@/components/yam3x/icon-button";
import { Icon } from "@/components/yam3x/icon";
import { Checkbox } from "@/components/yam3x/checkbox";
import { InlineMessage } from "@/components/yam3x/inline-message";
const viewport = ref<HTMLElement>();
const sendShortcutKey = "apeiria.webchat.send-shortcut.v1";
function readSendShortcut() {
  try {
    return localStorage.getItem(sendShortcutKey) === "ctrl-enter";
  } catch {
    return false;
  }
}
const ctrlEnter = ref(readSendShortcut());
const composer = ref<HTMLTextAreaElement>();
const sendShortcut = computed(() =>
  ctrlEnter.value ? "Control+Enter" : "Enter",
);
const sendHint = computed(() =>
  ctrlEnter.value
    ? "Ctrl+Enter 发送，Enter 换行"
    : "Enter 发送，Shift+Enter 换行",
);
function focusComposer() {
  composer.value?.focus();
}
watch(ctrlEnter, (enabled) => {
  try {
    localStorage.setItem(sendShortcutKey, enabled ? "ctrl-enter" : "enter");
  } catch {
    /* Keep the selected shortcut for this conversation when storage is unavailable. */
  }
});
let pinned = true;
function trackScroll() {
  const area = viewport.value;
  if (area)
    pinned = area.scrollHeight - area.scrollTop - area.clientHeight < 80;
}
async function older() {
  const area = viewport.value;
  const first = messages.value[0]?.id;
  const anchor =
    first === undefined
      ? null
      : area?.querySelector(`[data-message-id="${first}"]`);
  const top = anchor?.getBoundingClientRect().top;
  await read(true);
  await nextTick();
  if (area && anchor?.isConnected && top !== undefined)
    area.scrollTop += anchor.getBoundingClientRect().top - top;
}
async function latest() {
  pinned = true;
  await read(false, true);
}
const props = defineProps<{
  conversation: Conversation;
  trackReplies?: boolean;
}>();
const app = useApplication(),
  webchatApi = createWebChatApi(app),
  attachmentsApi = createAttachmentsApi(app),
  messageLookupApi = createMessageLookupApi(app),
  observationsApi = createAgentObservationsApi(app),
  chat = useChatState();
const { messages, busy, error, connection, more, mode, read } = useHistory(
  app,
  props.conversation.channel_id,
  { quietReconnect: true, appendOlder: true },
);
const draft = computed(() => chat.draft(props.conversation.id));
const references = ref(new Map<number, Message>());
const referenceError = ref(false);
const visibleMessages = computed(
  () => new Map(messages.value.map((message) => [message.id, message])),
);
function reference(id: number | undefined) {
  return id === undefined
    ? undefined
    : visibleMessages.value.get(id) || references.value.get(id);
}
const referenceIds = computed(() =>
  [
    ...new Set(
      [
        ...messages.value.map((message) => identity(message.reply_to)),
        draft.value.reply_to || undefined,
      ].filter((value): value is number => value !== undefined),
    ),
  ]
    .sort((a, b) => a - b)
    .join(","),
);
let referenceController = new AbortController(),
  referenceGeneration = 0;
watch(referenceIds, async (ids) => {
  referenceController.abort();
  referenceController = new AbortController();
  const own = ++referenceGeneration;
  references.value = new Map();
  referenceError.value = false;
  if (!ids) return;
  try {
    const values = await messageLookupApi.readByIds(
      props.conversation.channel_id,
      ids.split(",").map(Number),
      referenceController.signal,
    );
    if (alive && own === referenceGeneration)
      references.value = new Map(
        values.map((message) => [message.id, message]),
      );
  } catch {
    if (
      alive &&
      own === referenceGeneration &&
      !referenceController.signal.aborted
    )
      referenceError.value = true;
  }
});
const uploading = ref(false),
  uploadError = ref(""),
  fileInput = ref<HTMLInputElement>();
const processing = ref(new Map<number, Status>()),
  dispatchError = ref(""),
  dispatchBusy = ref(false);
const replyFailures = ref(new Map<number, string>());
let dispatchController = new AbortController(),
  dispatchGeneration = 0,
  dispatchAttempts = 0,
  dispatchTimer: ReturnType<typeof setTimeout> | undefined,
  alive = true;
const lifetime = new AbortController();
watch([messages, replyFailures], async () => {
  if (!pinned || mode.value !== "latest") return;
  await nextTick();
  if (pinned && viewport.value)
    viewport.value.scrollTop = viewport.value.scrollHeight;
});
const inputs = computed(() =>
  messages.value
    .filter(
      (message) =>
        message.direction === "in" && message.origin.kind === "human",
    )
    .map((message) => message.id)
    .join(","),
);
const needsDispatchRefresh = computed(
  () =>
    !!inputs.value &&
    (!!dispatchError.value ||
      inputs.value.split(",").some((id) => {
        const status = processing.value.get(Number(id));
        return status !== "processed" && status !== "unknown";
      })),
);
const pageVisible = ref(!document.hidden);
function updateVisibility() {
  pageVisible.value = !document.hidden;
}
onMounted(() =>
  document.addEventListener("visibilitychange", updateVisibility),
);
onScopeDispose(() =>
  document.removeEventListener("visibilitychange", updateVisibility),
);
watch(
  [inputs, () => props.trackReplies, pageVisible],
  ([ids, track, visible], _, onCleanup) => {
    if (!ids || !visible) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let delay = 2000;
    onCleanup(() => {
      controller.abort();
      clearTimeout(timer);
    });
    const requested = ids.split(",").map(Number);
    async function refresh() {
      try {
        const failures = await observationsApi.readReplyFailures(
          props.conversation.channel_id,
          requested,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        const current = replyFailures.value;
        if (
          current.size !== failures.length ||
          failures.some(
            ({ message_id, run_id }) => current.get(message_id) !== run_id,
          )
        )
          replyFailures.value = new Map(
            failures.map(({ message_id, run_id }) => [message_id, run_id]),
          );
      } catch {
        // A failed read cannot tell whether a message received an AI reply.
      } finally {
        if (!controller.signal.aborted && track) {
          timer = setTimeout(() => void refresh(), delay);
          delay = Math.min(delay * 2, 15000);
        }
      }
    }
    void refresh();
  },
);
async function refreshDispatches(automatic = false) {
  if (dispatchTimer) clearTimeout(dispatchTimer);
  dispatchTimer = undefined;
  if (!automatic) dispatchAttempts = 0;
  dispatchController.abort();
  dispatchController = new AbortController();
  const own = ++dispatchGeneration;
  dispatchError.value = "";
  if (!inputs.value) {
    processing.value = new Map();
    dispatchBusy.value = false;
    return;
  }
  dispatchBusy.value = true;
  try {
    const values = await webchatApi.readDispatches(
      inputs.value.split(",").map(Number),
      dispatchController.signal,
    );
    if (alive && own === dispatchGeneration) {
      const current = new Map<number, Status>(
        inputs.value.split(",").map((id) => [Number(id), "recorded"]),
      );
      for (const value of values) current.set(value.message_id, value.status);
      processing.value = current;
      const waiting = [...current.values()].some(
        (status) => status === "recorded" || status === "dispatching",
      );
      if (waiting && dispatchAttempts < 10) {
        dispatchAttempts++;
        dispatchTimer = setTimeout(() => void refreshDispatches(true), 2000);
      }
    }
  } catch (failure) {
    if (
      alive &&
      own === dispatchGeneration &&
      !dispatchController.signal.aborted
    )
      dispatchError.value =
        failure instanceof Error ? failure.message : "处理状态无法读取";
  } finally {
    if (alive && own === dispatchGeneration) dispatchBusy.value = false;
  }
}
watch(inputs, () => {
  processing.value = new Map();
  void refreshDispatches();
});
function add(file: Attachment) {
  if (draft.value.attachments.some((value) => value.id === file.id)) return;
  if (draft.value.attachments.length >= 10) {
    uploadError.value = "每条消息最多选择10个附件。";
    return;
  }
  draft.value.attachments.push(file);
}
async function upload(event: Event) {
  const input = event.target as HTMLInputElement,
    files = Array.from(input.files || []);
  input.value = "";
  if (uploading.value || props.conversation.archived) return;
  if (files.length + draft.value.attachments.length > 10) {
    uploadError.value = "每条消息最多选择10个附件。";
    return;
  }
  if (files.some((file) => !file.size || file.size > 32 * 1024 * 1024)) {
    uploadError.value = "附件须为非空文件，单个不超过32 MiB。";
    return;
  }
  uploading.value = true;
  uploadError.value = "";
  try {
    for (const file of files) {
      const stored = await attachmentsApi.upload(
        file.name,
        file,
        lifetime.signal,
      );
      if (!alive) return;
      add(stored);
    }
  } catch (failure) {
    if (alive && !lifetime.signal.aborted)
      uploadError.value = `${failure instanceof Error ? failure.message : "上传未确认"}。可在已有附件中核对，不会自动重传。`;
  } finally {
    if (alive) uploading.value = false;
  }
}
async function submit() {
  if (uploading.value) return;
  await chat.submit(props.conversation);
  if (alive) focusComposer();
}
function sendOnEnter(event: KeyboardEvent) {
  if (event.isComposing || event.key !== "Enter" || event.shiftKey) return;
  const shouldSend = ctrlEnter.value ? event.ctrlKey || event.metaKey : true;
  if (!shouldSend) return;
  event.preventDefault();
  void submit();
}
onMounted(() => read());
onScopeDispose(() => {
  alive = false;
  dispatchGeneration++;
  if (dispatchTimer) clearTimeout(dispatchTimer);
  dispatchController.abort();
  referenceGeneration++;
  referenceController.abort();
  lifetime.abort();
});
</script>
<template>
  <div class="chat-thread">
    <InlineMessage v-if="error" tone="error" announcement="polite"
      ><div class="section-toolbar">
        <span>{{ error }}</span
        ><Button variant="text" :disabled="busy" @click="latest"
          >重新读取</Button
        >
      </div></InlineMessage
    >
    <div ref="viewport" class="chat-history content-flow" @scroll="trackScroll">
      <div class="section-toolbar">
        <span class="type-label-medium" role="status">{{ connection }}</span
        ><Button
          v-if="mode !== 'latest'"
          variant="text"
          :disabled="busy"
          @click="latest"
          >返回最新</Button
        >
      </div>
      <div v-if="more">
        <Button variant="text" :disabled="busy" @click="older">更早消息</Button>
      </div>
      <p
        v-if="!messages.length && !busy && !error"
        class="type-body-large color-on-surface-variant"
      >
        暂无消息
      </p>
      <MessageTimeline
        :messages="messages"
        :references="references"
        :reference-error="referenceError"
        :readonly="conversation.archived"
        @reply="draft.reply_to = $event.id"
        @media-loaded="
          mode === 'latest' &&
          pinned &&
          viewport &&
          (viewport.scrollTop = viewport.scrollHeight)
        "
      >
        <template #after="{ message }">
          <div
            v-if="
              processing.has(message.id) &&
              processing.get(message.id) !== 'processed'
            "
            class="chat-dispatch-status type-label-medium color-on-surface-variant"
          >
            <span>{{ statuses[processing.get(message.id)!] }}</span>
            <RouterLink
              v-if="processing.get(message.id) === 'unknown'"
              to="/run/logs"
              custom
              v-slot="{ href, navigate }"
            >
              <Button variant="text" :href="href" @click="navigate"
                >运行日志</Button
              >
            </RouterLink>
          </div>
          <InlineMessage
            v-if="replyFailures.has(message.id)"
            class="chat-reply-failure"
            tone="error"
            announcement="off"
          >
            AI 回复失败
            <template #actions>
              <RouterLink
                :to="`/ai/records/${encodeURIComponent(replyFailures.get(message.id)!)}`"
                custom
                v-slot="{ href, navigate }"
              >
                <Button variant="text" :href="href" @click="navigate"
                  >执行记录</Button
                >
              </RouterLink>
            </template>
          </InlineMessage>
        </template>
      </MessageTimeline>
      <InlineMessage v-if="dispatchError" tone="error" announcement="polite">{{
        dispatchError
      }}</InlineMessage>
      <div v-if="needsDispatchRefresh">
        <Button
          variant="text"
          :disabled="dispatchBusy"
          @click="refreshDispatches()"
          >刷新状态</Button
        >
      </div>
    </div>
    <form
      v-if="!conversation.archived"
      class="chat-composer content-flow-small"
      @submit.prevent="submit"
    >
      <InlineMessage v-if="uploadError" tone="error" announcement="polite">{{
        uploadError
      }}</InlineMessage>
      <div v-if="draft.reply_to" class="section-toolbar">
        <span class="type-label-large"
          >引用：{{
            referenceText(reference(draft.reply_to), referenceError)
          }}</span
        ><Button
          variant="text"
          :disabled="chat.busy.value"
          @click="draft.reply_to = null"
          >取消引用</Button
        >
      </div>
      <div class="composer-surface" @click.self="focusComposer">
        <textarea
          ref="composer"
          v-model="draft.text"
          name="message"
          aria-label="消息"
          :aria-keyshortcuts="sendShortcut"
          :title="sendHint"
          placeholder="输入消息…"
          autocomplete="off"
          rows="1"
          maxlength="65536"
          :disabled="chat.busy.value"
          @keydown="sendOnEnter"
        />
        <Button
          type="submit"
          :title="sendHint"
          :disabled="
            uploading ||
            chat.busy.value ||
            !!chat.pending.value ||
            chat.invalid.value ||
            (!draft.text && !draft.attachments.length)
          "
          >{{
            uploading ? "上传中…" : chat.busy.value ? "提交中…" : "发送"
          }}</Button
        >
      </div>
      <ul
        v-if="draft.attachments.length"
        class="content-flow-small"
        aria-label="草稿附件"
      >
        <li
          v-for="file in draft.attachments"
          :key="file.id"
          class="section-toolbar"
        >
          <span class="type-body-medium preserved-text"
            >{{ file.name }}
            <Chip>{{ formatNumber(file.size) }} 字节</Chip></span
          ><Button
            variant="text"
            :disabled="chat.busy.value || uploading"
            @click="
              draft.attachments = draft.attachments.filter(
                (value) => value.id !== file.id,
              )
            "
            >移出草稿</Button
          >
        </li>
      </ul>
      <div class="chat-compose-actions">
        <div class="chat-tools">
          <input
            ref="fileInput"
            type="file"
            multiple
            hidden
            @change="upload"
          /><IconButton
            variant="standard"
            aria-label="上传附件"
            :disabled="
              uploading || chat.busy.value || draft.attachments.length >= 10
            "
            @click="fileInput?.click()"
            ><Icon name="attach_file" /></IconButton
          ><AttachmentPicker
            :excluded="draft.attachments.map((file) => file.id)"
            :disabled="
              uploading || chat.busy.value || draft.attachments.length >= 10
            "
            @select="add"
            ><template #trigger="{ show, disabled }"
              ><IconButton
                variant="standard"
                aria-label="选择已有附件"
                :disabled="disabled"
                @click="show"
                ><Icon
                  name="folder_open" /></IconButton></template></AttachmentPicker
          ><Checkbox
            v-if="conversation.kind === 'group'"
            v-model="draft.to_me"
            label="提及机器人"
            :disabled="chat.busy.value"
          /><Checkbox
            v-model="ctrlEnter"
            label="改用 Ctrl+Enter 发送"
            :disabled="chat.busy.value"
          />
        </div>
      </div>
    </form>
    <InlineMessage v-else tone="info"
      >此对话已归档，恢复后可发送新消息。</InlineMessage
    >
  </div>
</template>

<style scoped>
.chat-reply-failure {
  justify-self: end;
}
</style>
