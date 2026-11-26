<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { renderMessage } from "./message-markdown";
import { chatParts } from "./message-content";
import { referenceText } from "./message-reference";
import ChatImage from "./ChatImage.vue";
import { Icon } from "@/components/yam3x/icon";
import { IconButton } from "@/components/yam3x/icon-button";
import EntityAvatar from "./EntityAvatar.vue";
import MessageDetailsPanel from "./MessageDetailsPanel.vue";
import MediaItem from "./MediaItem.vue";
import { formatTime } from "@/shared/lib/format";
import type { Message } from "./types";
const props = withDefaults(
  defineProps<{
    message: Message;
    reference?: Message;
    referenceError?: boolean;
    readonly?: boolean;
    showMeta?: boolean;
    lastInGroup?: boolean;
    own?: boolean;
    detailsOpen?: boolean;
  }>(),
  { showMeta: true, lastInGroup: true, detailsOpen: false },
);
const parts = computed(() => chatParts(props.message));
const emit = defineEmits<{
  reply: [message: Message];
  mediaLoaded: [];
  details: [open: boolean];
}>();
const actionHost = ref<HTMLElement>();
const ownMessage = computed(
  () => props.own ?? props.message.direction === "in",
);
const senderName = computed(
  () => props.message.sender_name || props.message.sender,
);
const avatarIcon = computed(() =>
  props.message.sender_kind === "bot" ? "smart_toy" : "person",
);
function closeDetails() {
  emit("details", false);
  void nextTick(() =>
    actionHost.value
      ?.querySelector<HTMLElement>('[aria-label="查看消息详情"]')
      ?.focus(),
  );
}
</script>
<template>
  <article
    class="chat-message"
    :class="{
      'chat-message--own': ownMessage,
      'chat-message--grouped': !showMeta,
      'chat-message--last': lastInGroup,
    }"
    :aria-label="`消息 ${message.seq}`"
  >
    <div class="chat-message-row">
      <EntityAvatar
        v-if="showMeta"
        class="chat-avatar"
        :src="message.sender_avatar"
        :icon="avatarIcon"
      />
      <span v-else class="chat-avatar-spacer" aria-hidden="true"></span>
      <div class="chat-message-body">
        <div v-if="showMeta" class="chat-message-meta">
          <span class="chat-sender type-label-large" :title="senderName">{{
            senderName
          }}</span>
          <span class="type-label-small color-on-surface-variant">{{
            formatTime(message.sent_at_ms ?? message.created_at_ms)
          }}</span>
        </div>
        <div class="chat-bubble-wrap">
          <div class="chat-bubble content-flow-small">
            <p v-if="message.cleared" class="type-body-medium">正文已清理。</p>
            <template v-else>
              <p v-if="message.recalled" class="type-label-medium">
                平台已确认撤回
              </p>
              <p
                v-if="message.reply_to"
                class="type-label-medium color-on-surface-variant"
              >
                {{
                  reference?.sender_name || reference?.sender || "引用消息"
                }}：{{ referenceText(reference, !!referenceError) }}
              </p>
              <p
                v-if="
                  message.content.mentions.value.some(
                    (value) =>
                      value.kind === 'user' && value.target === 'webchat',
                  )
                "
                class="type-label-medium"
              >
                @WebChat
              </p>
              <template v-for="(part, index) in parts" :key="index">
                <div
                  v-if="part.type === 'text'"
                  class="markdown-content type-body-large"
                  v-html="renderMessage(part.text)"
                />
                <ChatImage
                  v-else-if="
                    part.media.source === 'attachment' &&
                    part.media.kind === 'image' &&
                    part.media.id
                  "
                  :id="part.media.id"
                  :name="part.media.name"
                  @loaded="emit('mediaLoaded')"
                />
                <MediaItem v-else :media="part.media" :message="message.id" />
              </template>
              <p
                v-if="!message.text && !message.content.media.value.length"
                class="type-body-medium color-on-surface-variant"
              >
                无文本投影
              </p>
            </template>
          </div>
          <div ref="actionHost" class="chat-message-actions">
            <IconButton
              v-if="!readonly"
              size="extra-small"
              variant="standard"
              aria-label="引用消息"
              @click="emit('reply', message)"
              ><Icon name="reply"
            /></IconButton>
            <IconButton
              size="extra-small"
              variant="standard"
              aria-label="查看消息详情"
              @click="emit('details', true)"
              ><Icon name="info"
            /></IconButton>
          </div>
        </div>
      </div>
    </div>
    <MessageDetailsPanel
      v-if="detailsOpen"
      :message="message"
      @close="closeDetails"
    />
  </article>
</template>
