<script setup lang="ts">
import CollectionPane from "@/shared/components/CollectionPane.vue";
import { EmptyState } from "@/components/yam3x/empty-state";
import { computed, onMounted, onScopeDispose, ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useApplication } from "@/shared/application";
import { createAccessApi } from "@/features/access/api";
import {
  createExtensionsApi,
  type ExtensionView,
} from "@/features/extensions/public";
import { FormField } from "@/components/yam3x/form-field";
import { List, ListAction } from "@/components/yam3x/list";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
import RuleEditor from "@/features/access/RuleEditor.vue";
import { SuperusersPanel } from "@/features/superusers/public";
import type { Policy } from "@/features/access/types";
const app = useApplication(),
  accessApi = createAccessApi(app),
  extensionsApi = createExtensionsApi(app),
  route = useRoute(),
  router = useRouter();
const policy = ref<Policy>();
const plugins = ref<ExtensionView[]>([]);
const busy = ref(false),
  error = ref(""),
  search = ref(""),
  moduleName = ref("");
const lifetime = new AbortController();
const superusers = computed(() => route.params.module === "superusers");
const plugin = computed(() =>
  route.params.module && !superusers.value ? String(route.params.module) : null,
);
const pluginName = computed(() => {
  const module = plugin.value;
  if (!module) return "";
  return (
    plugins.value.find((item) =>
      item.variants.some((variant) => variant.config.module === module),
    )?.name ?? ""
  );
});
const selected = computed(
  () =>
    plugin.value !== null || superusers.value || route.query.scope === "all",
);
const modules = computed(() =>
  Array.from(
    new Set([
      ...(plugins.value.flatMap((item) =>
        item.variants.map((variant) => variant.config.module),
      ) || []),
      ...(policy.value?.paused || []),
      ...(policy.value?.rules.flatMap((rule) =>
        rule.plugin === null ? [] : [rule.plugin],
      ) || []),
      ...(plugin.value ? [plugin.value] : []),
    ]),
  )
    .filter((module) =>
      module.toLowerCase().includes(search.value.toLowerCase()),
    )
    .sort(),
);
const basePath = "/extensions/access";
const path = (module: string) => `${basePath}/${encodeURIComponent(module)}`;
const allPath = computed(() => `${basePath}?scope=all`);
async function read() {
  busy.value = true;
  error.value = "";
  try {
    const value = await accessApi.readPolicy(lifetime.signal);
    if (!lifetime.signal.aborted) policy.value = value;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "策略无法读取";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
async function readModules() {
  try {
    const value = await extensionsApi.readExtensions("plugin", lifetime.signal);
    if (!lifetime.signal.aborted) plugins.value = value;
  } catch {
    /* Access rules remain usable when extension state is unavailable. */
  }
}
onMounted(() => {
  void read();
  void readModules();
});
onScopeDispose(() => lifetime.abort());
</script>
<template>
  <div class="content-flow">
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <div v-if="error && !policy">
      <Button variant="text" :disabled="busy" @click="read">重新读取</Button>
    </div>
    <p v-if="busy" class="type-body-medium" role="status">正在读取访问策略…</p>
    <CollectionPane :selected="selected" label="规则范围宽度">
      <template #directory>
        <List
          ><ListAction
            :href="`#${basePath}/superusers`"
            :aria-current="superusers ? 'page' : undefined"
            >超级用户</ListAction
          ><ListAction
            :href="`#${allPath}`"
            :aria-current="
              plugin === null && !superusers && selected ? 'page' : undefined
            "
            >全部插件规则</ListAction
          ></List
        >
        <template v-if="!superusers">
          <FormField float-label="always" label="搜索插件" width="100%"
            ><input
              v-model="search"
              type="search"
              name="access-search"
              autocomplete="off"
              spellcheck="false"
          /></FormField>
          <List
            ><RouterLink
              v-for="module in modules"
              :key="module"
              :to="path(module)"
              custom
              v-slot="{ href, navigate }"
              ><ListAction
                :href="href"
                :aria-current="plugin === module ? 'page' : undefined"
                @click="navigate"
                >{{ module }}</ListAction
              ></RouterLink
            ></List
          >
          <form
            class="content-flow-small"
            @submit.prevent="
              router.push(path(moduleName)).catch(() => undefined)
            "
          >
            <FormField
              float-label="always"
              label="其他插件的完整模块名"
              width="100%"
              ><input
                v-model="moduleName"
                name="access-module"
                autocomplete="off"
                autocapitalize="none"
                spellcheck="false"
                required
                maxlength="256"
                pattern="[A-Za-z_][A-Za-z0-9_\-]*(\.[A-Za-z_][A-Za-z0-9_\-]*)*"
            /></FormField>
            <div><Button type="submit" variant="text">打开规则</Button></div>
          </form>
        </template>
      </template>
      <template #detail="{ dual }">
        <RouterLink
          v-if="selected && !dual"
          :to="basePath"
          custom
          v-slot="{ href, navigate }"
        >
          <Button
            variant="text"
            :href="href"
            aria-label="返回规则范围"
            @click="navigate"
            >返回</Button
          >
        </RouterLink>
        <SuperusersPanel v-if="superusers" />
        <RuleEditor
          v-else-if="selected && policy"
          :key="JSON.stringify([plugin])"
          :plugin="plugin"
          :display-name="pluginName"
          :initial="policy"
          @committed="policy = $event"
        />
        <EmptyState
          v-else-if="!selected"
          title="选择规则范围"
          :heading-level="2"
          align="start"
        />
      </template>
    </CollectionPane>
  </div>
</template>
