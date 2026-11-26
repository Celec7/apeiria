<script setup lang="ts">
import { computed, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";
import { Button } from "@/components/yam3x/button";
import { EmptyState } from "@/components/yam3x/empty-state";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import { List, ListAction } from "@/components/yam3x/list";
import { useApplication } from "@/shared/application";
import { useResource } from "@/shared/composables/useResource";
import ExtensionConfigurationEditor from "./ExtensionConfigurationEditor.vue";
import { createExtensionsApi } from "./api";

const route = useRoute();
const api = createExtensionsApi(useApplication());
const section = computed(() => String(route.params.section));
const packageName = computed(() => String(route.params.package));
const requestedModule = computed(() => String(route.params.module || ""));
const field = computed(() =>
  typeof route.query.field === "string" ? route.query.field : undefined,
);
const back = computed(
  () => `/extensions/${section.value}/${encodeURIComponent(packageName.value)}`,
);
const { value, loading, error, reload } = useResource(
  (signal) =>
    api.readExtensions(
      section.value === "adapters" ? "adapter" : "plugin",
      signal,
    ),
  { errorMessage: "扩展读取失败" },
);
const item = computed(() =>
  value.value?.find(({ id }) => id === packageName.value),
);
const variant = computed(() =>
  requestedModule.value
    ? item.value?.variants.find(
        ({ id, config }) =>
          config.module === requestedModule.value ||
          id === requestedModule.value,
      )
    : item.value?.variants[0],
);
const title = computed(() => item.value?.name || packageName.value);
watch(section, reload, { immediate: true });
</script>

<template>
  <section
    class="settings-workspace"
    aria-labelledby="extension-settings-title"
  >
    <div>
      <RouterLink :to="back" custom v-slot="{ href, navigate }">
        <Button
          variant="text"
          :href="href"
          :aria-label="`返回 ${title}`"
          @click="navigate"
        >
          <template #icon><Icon name="arrow_back" /></template>返回
        </Button>
      </RouterLink>
    </div>
    <Heading
      id="extension-settings-title"
      :level="1"
      variant="headline"
      size="large"
      >{{ title }}设置</Heading
    >
    <LoadingIndicator v-if="loading" aria-label="读取扩展设置" />
    <InlineMessage v-else-if="error" tone="error" announcement="polite">
      {{ error }}
      <template #actions
        ><Button variant="text" @click="reload">重试</Button></template
      >
    </InlineMessage>
    <template
      v-else-if="item && variant && item.entry_actions.includes('configure')"
    >
      <List v-if="item.variants.length > 1" aria-label="配置入口">
        <RouterLink
          v-for="entry in item.variants"
          :key="entry.id"
          :to="`${back}/settings/${encodeURIComponent(entry.config.module)}`"
          custom
          v-slot="{ href, navigate }"
        >
          <ListAction
            :href="href"
            :aria-current="entry.id === variant.id ? 'page' : undefined"
            @click="navigate"
          >
            {{ entry.name || entry.label }}
          </ListAction>
        </RouterLink>
      </List>
      <ExtensionConfigurationEditor
        :key="variant.config.module"
        :section="variant.config.section"
        :module="variant.config.module"
        :display-name="variant.name || title"
        :focus-field="field"
      />
    </template>
    <EmptyState v-else title="暂无配置入口" :heading-level="2" align="start" />
  </section>
</template>

<style scoped>
.settings-workspace {
  display: grid;
  gap: var(--md-sys-spacing-16);
  max-inline-size: 48rem;
}
.settings-workspace h1 {
  overflow-wrap: anywhere;
}
</style>
