<script setup lang="ts">
import { RouterLink } from "vue-router";
import { Card } from "@/components/yam3x/card";
import { Icon } from "@/components/yam3x/icon";

defineProps<{
  items: readonly {
    title: string;
    supporting: string;
    route: string;
    icon: string;
  }[];
}>();
</script>

<template>
  <div class="shortcut-grid">
    <RouterLink
      v-for="item in items"
      :key="item.route"
      :to="item.route"
      custom
      v-slot="{ href, navigate }"
    >
      <Card :href="href" variant="outlined" @click="navigate">
        <template #content>
          <div class="shortcut-card">
            <span class="shortcut-icon">
              <Icon :name="item.icon" />
            </span>
            <span class="shortcut-copy">
              <span class="type-title-small">{{ item.title }}</span>
              <span class="type-body-small color-on-surface-variant">{{
                item.supporting
              }}</span>
            </span>
            <Icon name="arrow_forward" class="shortcut-arrow" />
          </div>
        </template>
      </Card>
    </RouterLink>
  </div>
</template>

<style scoped>
.shortcut-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--md-sys-spacing-12);
}
.shortcut-card {
  display: flex;
  align-items: center;
  gap: var(--md-sys-spacing-12);
  min-inline-size: 0;
}
.shortcut-icon {
  display: grid;
  place-items: center;
  flex: none;
  inline-size: 2.5rem;
  block-size: 2.5rem;
  border-radius: var(--md-sys-shape-corner-small);
  background: var(--md-sys-color-surface-container-high);
  color: var(--md-sys-color-on-surface-variant);
}
.shortcut-copy {
  display: grid;
  flex: 1;
  gap: var(--md-sys-spacing-4);
  min-inline-size: 0;
}
.shortcut-copy > span {
  overflow-wrap: anywhere;
}
.shortcut-arrow {
  flex: none;
  color: var(--md-sys-color-on-surface-variant);
}
@media (max-width: 599.98px) {
  .shortcut-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
