<script setup lang="ts">
import type { SettingsStatusTone } from "./settings.types";

withDefaults(defineProps<{ label: string; tone?: SettingsStatusTone }>(), {
  tone: "default",
});
</script>

<template>
  <span class="settings-status" :class="`settings-status--${tone}`">{{
    label
  }}</span>
</template>

<style scoped>
.settings-status {
  display: inline-flex;
  min-block-size: 24px;
  align-items: center;
  padding-inline: var(--md-sys-spacing-12);
  border: 1px solid
    color-mix(in srgb, currentColor 40%, transparent);
  border-radius: var(--md-sys-shape-corner-full);
  color: var(--md-sys-color-on-surface-variant);
  font: var(--md-sys-typescale-label-medium-font);
  white-space: nowrap;
}

.settings-status--enabled {
  color: var(--md-sys-color-primary);
}

.settings-status--modified {
  color: var(--md-sys-color-tertiary);
}

.settings-status--pending {
  color: var(--md-sys-color-error);
}

.settings-status--unknown,
.settings-status--readonly,
.settings-status--default,
.settings-status--disabled {
  color: var(--md-sys-color-on-surface-variant);
}

@media (forced-colors: active) {
  .settings-status {
    border-color: CanvasText;
    color: CanvasText;
  }
}
</style>
