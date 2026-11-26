<script setup lang="ts">
import { RouterLink } from "vue-router";
import { Button } from "@/components/yam3x/button";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";

withDefaults(
  defineProps<{
    title?: string;
    backTo?: string;
    backLabel?: string;
  }>(),
  { backLabel: "返回" },
);
</script>

<template>
  <section class="settings-section">
    <div v-if="backTo" class="settings-section__back">
      <RouterLink :to="backTo" custom v-slot="{ href, navigate }">
        <Button
          variant="text"
          :href="href"
          :aria-label="backLabel"
          @click="navigate"
        >
          <template #icon><Icon name="arrow_back" /></template>{{ backLabel }}
        </Button>
      </RouterLink>
    </div>
    <Heading v-if="title" :level="1" variant="headline" size="large">{{
      title
    }}</Heading>
    <slot />
    <slot name="bar" />
  </section>
</template>

<style scoped>
.settings-section {
  display: grid;
  gap: var(--md-sys-spacing-16);
  max-inline-size: 48rem;
  min-inline-size: 0;
}

.settings-section__back {
  justify-self: start;
}
</style>
