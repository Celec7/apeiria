<script setup lang="ts">
import { onMounted, ref } from "vue";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { IconButton } from "@/components/yam3x/icon-button";
import MessageDetails from "./MessageDetails.vue";
import { time, type Message } from "./types";
const props = defineProps<{ message: Message }>();
const emit = defineEmits<{ close: [] }>();
const panel = ref<HTMLElement>();
onMounted(() => panel.value?.focus());
</script>
<template>
  <section
    ref="panel"
    class="message-details-panel"
    role="region"
    tabindex="-1"
    :aria-label="`消息 ${props.message.seq} 详情`"
    @keydown.esc.stop="emit('close')"
  >
    <header class="message-details-header">
      <div class="message-details-heading">
        <Heading :level="3" variant="title" size="small"
          >消息 #{{ props.message.seq }}</Heading
        >
        <p class="type-label-medium color-on-surface-variant">
          {{ props.message.direction === "in" ? "接收" : "发送" }} ·
          {{ time(props.message.sent_at_ms ?? props.message.created_at_ms) }}
        </p>
      </div>
      <IconButton
        variant="standard"
        aria-label="关闭消息详情"
        @click="emit('close')"
      >
        <Icon name="close" />
      </IconButton>
    </header>
    <div class="message-details-scroll">
      <MessageDetails :message="props.message" :heading-level="4" />
    </div>
  </section>
</template>

<style scoped>
.message-details-panel {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-inline-size: 0;
  max-block-size: min(46dvh, 32rem);
  overflow: hidden;
  border: 1px solid var(--md-sys-color-outline-variant);
  border-radius: var(--md-sys-shape-corner-large);
  background: var(--md-sys-color-surface-container-low);
}
.message-details-panel:focus-visible {
  outline: 2px solid var(--md-sys-color-secondary);
  outline-offset: 2px;
}
.message-details-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-sys-spacing-8);
  min-inline-size: 0;
  padding: var(--md-sys-spacing-8) var(--md-sys-spacing-8)
    var(--md-sys-spacing-8) var(--md-sys-spacing-16);
  border-block-end: 1px solid var(--md-sys-color-outline-variant);
}
.message-details-heading {
  display: grid;
  gap: 2px;
  min-inline-size: 0;
}
.message-details-scroll {
  min-block-size: 0;
  overflow: auto;
  overscroll-behavior: contain;
  padding: var(--md-sys-spacing-12);
  scrollbar-gutter: stable;
}
</style>
