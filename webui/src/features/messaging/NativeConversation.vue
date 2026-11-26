<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { useHistory } from "./history";
import { createNativeSendApi } from "./native-send-api";
import MessageTimeline from "./MessageTimeline.vue";
import EntityAvatar from "./EntityAvatar.vue";
import { Button } from "@/components/yam3x/button";
import { EmptyState } from "@/components/yam3x/empty-state";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { channelLabel, kinds, type Channel, type Message } from "./types";
const props = defineProps<{ channel: Channel }>();
const app = useApplication();
const sendApi = createNativeSendApi(app);
const {
  messages,
  busy,
  error,
  query,
  appliedQuery,
  mode,
  connection,
  more,
  read,
} = useHistory(app, props.channel.id, { appendOlder: true });
const viewport = ref<HTMLElement>();
const textarea = ref<HTMLTextAreaElement>();
const searchInput = ref<HTMLInputElement>();
const searchOpen = ref(false);
const draft = ref(""),
  replyTo = ref<number | null>(null),
  sending = ref(false),
  sendError = ref("");
const replyMessage = computed(() =>
  replyTo.value === null
    ? undefined
    : messages.value.find((message) => message.id === replyTo.value),
);
const sendFailure: Record<string, string> = {
  bot_disconnected: "机器人当前未连接",
  adapter_mismatch: "平台适配器不匹配",
  unsupported_destination: "当前会话类型不支持发送",
  exporter_unavailable: "当前平台不支持发送",
  unsupported_content: "当前平台不支持此内容",
  reply_reference_unavailable: "该消息缺少可引用的平台标识",
  platform_rejected: "平台拒绝了这条消息",
  transport_error: "发送结果未确认，请核对历史",
};
function failureText(code: string | null) {
  return code ? (sendFailure[code] ?? "发送失败") : "发送失败";
}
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
function toggleSearch() {
  searchOpen.value = !searchOpen.value;
  if (searchOpen.value) void nextTick(() => searchInput.value?.focus());
}
async function search() {
  await read();
  if (!query.value.trim()) searchOpen.value = false;
}
async function latest() {
  searchOpen.value = false;
  pinned = true;
  query.value = "";
  await read(false, true);
}
function reply(message: Message) {
  replyTo.value = message.id;
  void nextTick(() => textarea.value?.focus());
}
function focusComposer() {
  textarea.value?.focus();
}
function sendOnEnter(event: KeyboardEvent) {
  if (event.isComposing || event.key !== "Enter" || event.shiftKey) return;
  event.preventDefault();
  void submit();
}
async function submit() {
  const text = draft.value.trim();
  if (!text || sending.value) return;
  sending.value = true;
  sendError.value = "";
  const sentReply = replyTo.value;
  try {
    const result = await sendApi.send(props.channel.id, {
      text,
      ...(sentReply === null ? {} : { reply_to: sentReply }),
      request_id: crypto.randomUUID(),
    });
    if (result.status === "sent") {
      draft.value = "";
      replyTo.value = null;
      pinned = true;
      await read(false, true);
    } else if (result.status === "unknown") {
      sendError.value = "发送结果未确认；请先核对历史，不会自动重发。";
      await read(false, true);
    } else {
      sendError.value = `${failureText(result.code)}。`;
    }
  } catch (failure) {
    sendError.value =
      failure instanceof Error ? failure.message : "发送结果未确认";
  } finally {
    sending.value = false;
    void nextTick(focusComposer);
  }
}
watch([messages, busy], async () => {
  if (!pinned) return;
  await nextTick();
  if (pinned && viewport.value)
    viewport.value.scrollTop = viewport.value.scrollHeight;
});
onMounted(() => read());
</script>
<template>
  <div class="chat-detail-top">
    <div class="conversation-header">
      <div class="conversation-heading">
        <Button
          class="conversation-back"
          variant="text"
          href="#/messages"
          aria-label="返回会话目录"
          ><template #icon><Icon name="arrow_back" /></template
        ></Button>
        <EntityAvatar
          class="conversation-avatar conversation-avatar--header"
          :src="channel.avatar_url"
          :icon="channel.kind === 'group' ? 'forum' : 'chat'"
        />
        <div class="conversation-heading-text">
          <Heading
            :level="2"
            variant="title"
            size="medium"
            class="conversation-title"
            :title="channel.display_name || channel.target"
            >{{ channelLabel(channel) }}</Heading
          >
          <p class="conversation-subtitle">
            <span>{{ channel.platform }}</span
            ><span aria-hidden="true"> · </span
            ><span>{{ kinds[channel.kind] }}</span>
          </p>
        </div>
      </div>
      <div class="conversation-actions">
        <Button
          variant="text"
          :aria-label="searchOpen ? '关闭消息搜索' : '搜索消息'"
          @click="toggleSearch"
        >
          <template #icon><Icon name="search" /></template>
          搜索
        </Button>
        <Button variant="text" :disabled="busy" @click="read()">刷新</Button>
      </div>
    </div>
    <form v-if="searchOpen" class="message-search" @submit.prevent="search()">
      <input
        ref="searchInput"
        v-model="query"
        name="message-search"
        autocomplete="off"
        spellcheck="false"
        maxlength="256"
        type="search"
        placeholder="搜索消息正文"
        aria-label="搜索消息正文"
        :disabled="busy"
      />
      <Button type="submit" variant="text" :disabled="busy">搜索</Button>
      <Button
        v-if="mode !== 'latest'"
        type="button"
        variant="text"
        :disabled="busy"
        @click="latest"
        >返回最新</Button
      >
    </form>
  </div>
  <div class="chat-thread">
    <div ref="viewport" class="chat-history content-flow" @scroll="trackScroll">
      <div class="chat-history-status">
        <span class="type-label-medium" role="status">{{ connection }}</span>
        <span v-if="appliedQuery" class="type-label-medium"
          >搜索：{{ appliedQuery }}</span
        >
        <Button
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
      <InlineMessage v-if="error" tone="error" announcement="polite">{{
        error
      }}</InlineMessage>
      <EmptyState
        v-if="!messages.length && !busy && !error"
        :title="mode === 'search' ? '无匹配消息' : '暂无消息'"
        :heading-level="3"
        align="start"
      />
      <MessageTimeline
        v-else
        :messages="messages"
        :readonly="false"
        own-direction="out"
        @reply="reply"
      />
    </div>
    <form class="chat-composer content-flow-small" @submit.prevent="submit">
      <InlineMessage v-if="sendError" tone="error" announcement="polite">{{
        sendError
      }}</InlineMessage>
      <div v-if="replyTo !== null" class="chat-reply-strip">
        <span class="type-label-large"
          >引用：{{
            replyMessage?.sender_name || replyMessage?.sender || "消息"
          }}</span
        >
        <Button
          variant="text"
          type="button"
          :disabled="sending"
          @click="replyTo = null"
          >取消引用</Button
        >
      </div>
      <div class="composer-surface" @click.self="focusComposer">
        <textarea
          ref="textarea"
          v-model="draft"
          name="message"
          aria-label="消息"
          aria-keyshortcuts="Enter"
          title="Enter 发送，Shift+Enter 换行"
          placeholder="输入消息…"
          autocomplete="off"
          rows="1"
          maxlength="65536"
          :disabled="sending"
          @keydown="sendOnEnter"
        />
        <Button
          type="submit"
          title="Enter 发送，Shift+Enter 换行"
          :disabled="sending || !draft.trim()"
          >{{ sending ? "发送中…" : "发送" }}</Button
        >
      </div>
    </form>
  </div>
</template>
