<script setup lang="ts">
import { Chip } from "@/components/yam3x/chips";

defineProps<{ hint?: string; status?: string; value?: string }>();
</script>

<template>
  <span v-if="hint || status" class="field-supporting">
    <span v-if="hint">{{ hint }}</span>
    <span v-if="status" class="field-supporting">
      <Chip>{{ status }}</Chip>
      <span v-if="value" class="default-preview">{{ value }}</span>
    </span>
  </span>
</template>

<style scoped>
.field-supporting {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-4) var(--md-sys-spacing-8);
  max-inline-size: 100%;
}
.default-preview {
  overflow-wrap: anywhere;
}
</style>
