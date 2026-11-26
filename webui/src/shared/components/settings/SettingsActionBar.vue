<script setup lang="ts">
import { computed } from "vue";
import { Button } from "@/components/yam3x/button";
import type { SettingsActionState } from "./settings.types";

const props = withDefaults(
  defineProps<{
    state: SettingsActionState;
    busy?: boolean;
    canSave?: boolean;
    canDiscard?: boolean;
    canRestart?: boolean;
  }>(),
  {
    busy: false,
    canSave: true,
    canDiscard: true,
    canRestart: false,
  },
);
const emit = defineEmits<{
  save: [];
  discard: [];
  reconcile: [];
  adoptObserved: [];
  rebase: [];
  restart: [];
}>();
const status = computed(
  () =>
    ({
      clean: "已保存",
      dirty: "未保存",
      pending: "待重启",
      unknown: "状态未知",
      blocked: "版本冲突",
      observed: "文件版本已变更",
    })[props.state],
);
</script>

<template>
  <div class="settings-action-bar" role="group" aria-label="设置操作">
    <span
      class="settings-action-bar__status"
      :class="`settings-action-bar__status--${state}`"
      role="status"
      >{{ status }}</span
    >
    <div class="settings-action-bar__actions">
      <template v-if="state === 'dirty'">
        <Button
          v-if="canDiscard"
          variant="text"
          :disabled="busy"
          @click="emit('discard')"
          >放弃修改</Button
        >
        <Button
          variant="filled"
          :disabled="busy || !canSave"
          @click="emit('save')"
          >{{ busy ? "正在保存…" : "保存" }}</Button
        >
      </template>
      <template v-else-if="state === 'pending'">
        <Button
          v-if="canRestart"
          variant="filled"
          :disabled="busy"
          @click="emit('restart')"
          >立即重启</Button
        >
      </template>
      <template v-else-if="state === 'blocked'">
        <Button
          variant="outlined"
          :disabled="busy"
          @click="emit('reconcile')"
          >读取版本</Button
        >
      </template>
      <template v-else-if="state === 'observed'">
        <Button
          variant="outlined"
          :disabled="busy"
          @click="emit('adoptObserved')"
          >采用文件</Button
        >
        <Button variant="text" :disabled="busy" @click="emit('rebase')"
          >保留草稿</Button
        >
      </template>
    </div>
  </div>
</template>

<style scoped>
.settings-action-bar {
  position: sticky;
  inset-block-end: 0;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-16);
  padding-block: var(--md-sys-spacing-12);
  border-block-start: 1px solid var(--md-sys-color-outline-variant);
  background: var(--md-sys-color-surface);
}

.settings-action-bar__status {
  color: var(--md-sys-color-on-surface-variant);
  font: var(--md-sys-typescale-label-large-font);
}

.settings-action-bar__status--dirty {
  color: var(--md-sys-color-tertiary);
}

.settings-action-bar__status--pending {
  color: var(--md-sys-color-error);
}

.settings-action-bar__actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
}
</style>
