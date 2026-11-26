<script setup lang="ts">
import { computed, ref } from "vue";
import ChatMessage from "./ChatMessage.vue";
import { identity, type Message } from "./types";
import { messageTimeline } from "./timeline";
const props = defineProps<{
  messages: readonly Message[];
  references?: ReadonlyMap<number, Message>;
  referenceError?: boolean;
  readonly?: boolean;
  ownDirection?: "in" | "out";
}>();
const emit = defineEmits<{
  reply: [message: Message];
  mediaLoaded: [];
}>();
const entries = computed(() => messageTimeline(props.messages));
const openId = ref<number>();
function reference(message: Message) {
  const id = identity(message.reply_to);
  return id === undefined ? undefined : props.references?.get(id);
}
function setDetails(message: Message, open: boolean) {
  openId.value = open ? message.id : undefined;
}
</script>
<template>
  <div
    class="message-timeline content-flow"
    role="log"
    aria-live="polite"
    aria-relevant="additions text"
    aria-label="消息记录"
  >
    <template v-for="entry in entries" :key="entry.key">
      <div
        v-if="entry.kind === 'date'"
        class="chat-date-divider"
        role="separator"
        :aria-label="entry.label"
      >
        <span>{{ entry.label }}</span>
      </div>
      <div
        v-else
        :data-message-id="entry.message.id"
        class="chat-message-entry content-flow-small"
        :class="{ 'chat-message-entry--grouped': !entry.first }"
      >
        <ChatMessage
          :message="entry.message"
          :reference="reference(entry.message)"
          :reference-error="referenceError"
          :readonly="readonly"
          :show-meta="entry.first"
          :last-in-group="entry.last"
          :own="entry.message.direction === (ownDirection ?? 'in')"
          :details-open="openId === entry.message.id"
          @details="setDetails(entry.message, $event)"
          @reply="emit('reply', $event)"
          @media-loaded="emit('mediaLoaded')"
        />
        <slot name="after" :message="entry.message" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.message-timeline {
  gap: 0;
  min-inline-size: 0;
}
.chat-message-entry {
  padding-block-start: var(--md-sys-spacing-8);
}
.chat-message-entry--grouped {
  padding-block-start: var(--md-sys-spacing-4);
}
.chat-date-divider {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: var(--md-sys-spacing-12);
  padding-block: var(--md-sys-spacing-12) var(--md-sys-spacing-8);
  color: var(--md-sys-color-on-surface-variant);
  font-family: var(--md-sys-typescale-label-medium-font-family);
  font-size: var(--md-sys-typescale-label-medium-font-size);
  font-weight: var(--md-sys-typescale-label-medium-font-weight);
  line-height: var(--md-sys-typescale-label-medium-line-height);
  letter-spacing: var(--md-sys-typescale-label-medium-tracking);
}
.chat-date-divider::before,
.chat-date-divider::after {
  content: "";
  block-size: 1px;
  background: var(--md-sys-color-outline-variant);
}
</style>
