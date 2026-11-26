<script setup lang="ts">
import { RouterLink } from "vue-router";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { List, ListAction } from "@/components/yam3x/list";
import SettingsStatus from "./SettingsStatus.vue";
import type { SettingsCard, SettingsGroup } from "./settings.types";

defineProps<{ groups: SettingsGroup[]; label: string }>();
const emit = defineEmits<{ select: [item: SettingsCard] }>();

function activate(item: SettingsCard): void {
  if (!item.href && !item.to) emit("select", item);
}
</script>

<template>
  <section class="settings-catalog" :aria-label="label">
    <section
      v-for="(group, index) in groups"
      :key="group.title ?? index"
      class="settings-catalog__group"
    >
      <Heading v-if="group.title" :level="2" variant="title" size="small">{{
        group.title
      }}</Heading>
      <List
        variant="segmented"
        class="tonal-list"
        :aria-label="group.title ?? label"
      >
        <template v-for="item in group.items" :key="item.id">
          <RouterLink
            v-if="item.to"
            :to="item.to"
            custom
            v-slot="{ href, navigate }"
          >
            <ListAction :href="href" @click="navigate">
              <template v-if="item.icon" #leading>
                <span class="settings-catalog__icon">
                  <Icon :name="item.icon" />
                </span>
              </template>
              {{ item.title }}
              <template v-if="item.summary" #supporting-text>{{
                item.summary
              }}</template>
              <template #trailing>
                <span class="settings-catalog__trailing">
                  <SettingsStatus
                    v-if="item.status"
                    :label="item.status.label"
                    :tone="item.status.tone"
                  />
                  <Icon class="list-chevron" name="chevron_right" />
                </span>
              </template>
            </ListAction>
          </RouterLink>
          <ListAction v-else :href="item.href" @click="activate(item)">
            <template v-if="item.icon" #leading>
              <span class="settings-catalog__icon">
                <Icon :name="item.icon" />
              </span>
            </template>
            {{ item.title }}
            <template v-if="item.summary" #supporting-text>{{
              item.summary
            }}</template>
            <template #trailing>
              <span class="settings-catalog__trailing">
                <SettingsStatus
                  v-if="item.status"
                  :label="item.status.label"
                  :tone="item.status.tone"
                />
                <Icon class="list-chevron" name="chevron_right" />
              </span>
            </template>
          </ListAction>
        </template>
      </List>
    </section>
  </section>
</template>

<style scoped>
.settings-catalog {
  display: grid;
  gap: var(--md-sys-spacing-24);
  max-inline-size: 64rem;
  min-inline-size: 0;
}

.settings-catalog__group {
  display: grid;
  gap: var(--md-sys-spacing-8);
  min-inline-size: 0;
}

.settings-catalog__icon {
  display: inline-flex;
  inline-size: 40px;
  block-size: 40px;
  align-items: center;
  justify-content: center;
  border-radius: var(--md-sys-shape-corner-full);
  background: var(--md-sys-color-surface-container-high);
  color: var(--md-sys-color-primary);
}

.settings-catalog__trailing {
  display: inline-flex;
  align-items: center;
  gap: var(--md-sys-spacing-8);
  min-inline-size: 0;
}
</style>
