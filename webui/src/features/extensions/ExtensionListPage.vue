<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Chip, ChipSet, FilterChip } from "@/components/yam3x/chips";
import { Dialog } from "@/components/yam3x/dialog";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import {
  ExpandableListItem,
  List,
  ListAction,
  ListItem,
} from "@/components/yam3x/list";
import { Select } from "@/components/yam3x/select";
import { useApplication } from "@/shared/application";
import { useRestart } from "@/shared/restart";
import CollectionPane from "@/shared/components/CollectionPane.vue";
import {
  Descriptions,
  type DescriptionItem,
} from "@/components/yam3x/descriptions";
import { EmptyState } from "@/components/yam3x/empty-state";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import { Switch } from "@/components/yam3x/switch";
import { Toolbar } from "@/components/yam3x/toolbar";
import { createExtensionsApi } from "./api";
import { waitForJob } from "./jobs";
import InstallExtensionDialog from "./InstallExtensionDialog.vue";
import { messageOf } from "@/shared/lib/errors";
import { friendlyName, runtimeText, updateText } from "./labels";
import type {
  EntryCandidate,
  EnvironmentProblem,
  ExtensionVariant,
  ExtensionView,
  InstallResult,
  JobView,
  Kind,
  UpdateView,
} from "./types";

const props = defineProps<{ kind: Kind }>();
const app = useApplication();
const api = createExtensionsApi(app);
const restart = useRestart();
const route = useRoute();
const router = useRouter();
const items = ref<ExtensionView[]>([]);
const updates = ref<UpdateView[]>([]);
const selectedExtras = ref<string[]>([]);
const dependenciesOnly = ref(false);
const installOpen = ref(false);
const selectionOpen = ref(false);
const selectionPackage = ref("");
const selectionEntries = ref<EntryCandidate[]>([]);
const selectionModule = ref("");
const selectionBusy = ref(false);
const selectionError = ref("");
const healthProblems = ref<EnvironmentProblem[]>([]);
const inventoryError = ref("");
const environmentOpen = ref(false);
const environmentIssueCount = computed(
  () => Number(Boolean(inventoryError.value)) + healthProblems.value.length,
);
const hasEnvironmentIssues = computed(() => environmentIssueCount.value > 0);
const removeOpen = ref(false);
const keepConfig = ref(false);
const busy = ref(false);
const loading = ref(true);
const error = ref("");
const notice = ref("");
const lifetime = new AbortController();

const section = computed(() =>
  props.kind === "plugin" ? "plugins" : "adapters",
);
const label = computed(() => (props.kind === "plugin" ? "插件" : "适配器"));
const selectedId = computed(() =>
  typeof route.params.module === "string" ? route.params.module : undefined,
);
const current = computed(() =>
  items.value.find((item) => item.id === selectedId.value),
);
const dependencyCount = computed(
  () => items.value.filter((item) => item.origin === "dependency").length,
);
const visibleItems = computed(() =>
  dependenciesOnly.value
    ? items.value.filter((item) => item.origin === "dependency")
    : items.value.filter((item) => item.origin !== "dependency"),
);
const selectionOptions = computed(() =>
  selectionEntries.value
    .filter((item) => item.available)
    .map((item) => ({ value: item.module, label: item.module })),
);
const canUpdate = computed(
  () => current.value?.package_actions.includes("update") ?? false,
);
const canUninstall = computed(
  () => current.value?.package_actions.includes("uninstall") ?? false,
);
const canToggle = computed(
  () => current.value?.entry_actions.includes("enable") ?? false,
);
const canConfigure = computed(
  () => current.value?.entry_actions.includes("configure") ?? false,
);
const restartNeeded = computed(() => app.instance.value?.restart_required);
const updateFor = computed(() => {
  const map = new Map(
    updates.value.map((item) => [canonical(item.package), item]),
  );
  return (item: ExtensionView) => map.get(canonical(item.id));
});
const extrasDirty = computed(() => {
  if (!current.value) return false;
  const before = [...current.value.extras.selected].sort().join("\u0000");
  const after = [...selectedExtras.value].sort().join("\u0000");
  return before !== after;
});

function originText(origin: ExtensionView["origin"]): string {
  return {
    extension: "扩展安装",
    application: "随应用安装",
    builtin: "内置",
    dependency: "依赖",
  }[origin];
}

function canonical(value: string): string {
  return value.toLowerCase().replace(/[-_.]+/g, "-");
}

function path(id?: string): string {
  return id
    ? `/extensions/${section.value}/${encodeURIComponent(id)}`
    : `/extensions/${section.value}`;
}

function settingsPath(variant: ExtensionVariant) {
  const { section, package: packageName, module } = variant.config;
  return `/extensions/${section}/${encodeURIComponent(packageName)}/settings/${encodeURIComponent(module)}`;
}

const packageFacts = computed<DescriptionItem[]>(() => {
  const item = current.value;
  if (!item) return [];
  return [
    { key: "version", label: "版本", value: item.version ?? "—" },
    { key: "origin", label: "来源", value: originText(item.origin) },
    ...(item.required_by.length
      ? [
          {
            key: "required",
            label: "被依赖",
            value: item.required_by.join("、"),
            fullWidth: true,
          },
        ]
      : []),
  ];
});

async function refresh() {
  loading.value = true;
  error.value = "";
  try {
    const value = await api.readExtensions(props.kind, lifetime.signal);
    items.value = value;
    if (current.value)
      selectedExtras.value = [...current.value.extras.selected];
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : `${label.value}读取失败`;
  } finally {
    if (!lifetime.signal.aborted) loading.value = false;
  }
}

async function readStatus() {
  healthProblems.value = [];
  inventoryError.value = "";
  try {
    const status = await api.readStatus(lifetime.signal);
    if (lifetime.signal.aborted) return;
    healthProblems.value = (status.environment?.problems ?? []).filter(
      (problem) => problem.code !== "not-initialized",
    );
    inventoryError.value = status.inventory_error ?? "";
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "扩展状态无法读取";
  }
}

async function run(operation: Promise<JobView>): Promise<JobView | undefined> {
  if (busy.value) return undefined;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const admitted = await operation;
    const job = await waitForJob(api, admitted.id, lifetime.signal);
    if (job.status !== "running") {
      if (job.status === "failed" || job.status === "partial")
        error.value = job.error || "操作未完全完成";
      else notice.value = "操作完成";
      await refresh();
      return job;
    }
    error.value = "操作仍在执行，请稍后刷新状态";
    return undefined;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = messageOf(failure, "操作未完成");
    return undefined;
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

async function admitted(job: JobView) {
  const settled = await run(Promise.resolve(job));
  const value = settled?.result as InstallResult | null | undefined;
  const entries = value?.entries ?? [];
  if (settled?.kind === "install" && value?.selection_required) {
    const selectable = entries.filter(
      (entry) => entry.kind === props.kind && entry.available,
    );
    if (!selectable.length) {
      error.value = `已安装，但没有可用的${label.value}入口。`;
      return;
    }
    selectionPackage.value = value.package.name;
    selectionEntries.value = selectable;
    selectionModule.value = selectable[0].module;
    selectionError.value = "";
    selectionOpen.value = true;
    return;
  }
  if (settled?.kind === "install" && !entries.some((entry) => entry.enabled))
    error.value = `已安装，但没有找到可启用的${label.value}。`;
  if (value?.package?.name)
    void router.push(path(value.package.name)).catch(() => undefined);
}

async function selectEntry() {
  if (!selectionPackage.value || !selectionModule.value || selectionBusy.value)
    return;
  selectionBusy.value = true;
  selectionError.value = "";
  const packageName = selectionPackage.value;
  try {
    await api.selectEntry(
      props.kind,
      packageName,
      selectionModule.value,
      true,
      lifetime.signal,
    );
    selectionOpen.value = false;
    notice.value = "已保存，重启后生效";
    await refresh();
    await router.push(path(packageName));
  } catch (failure) {
    if (!lifetime.signal.aborted)
      selectionError.value =
        failure instanceof Error ? failure.message : "入口保存失败";
  } finally {
    if (!lifetime.signal.aborted) selectionBusy.value = false;
  }
}

async function checkUpdates() {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    updates.value = await api.checkUpdates(lifetime.signal);
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "更新检查失败";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

async function updateCurrent() {
  if (!current.value || !canUpdate.value) return;
  await run(api.update(props.kind, current.value.id, lifetime.signal));
}

async function toggle(variant: ExtensionVariant, enabled: boolean) {
  if (!current.value || !canToggle.value || busy.value) return;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    await api.setEnabled(
      props.kind,
      current.value.id,
      enabled,
      variant.id,
      lifetime.signal,
    );
    notice.value = "已保存，重启后生效";
    await refresh();
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "启用状态保存失败";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

function toggleExtra(name: string, checked: boolean) {
  selectedExtras.value = checked
    ? [...new Set([...selectedExtras.value, name])]
    : selectedExtras.value.filter((item) => item !== name);
}

async function applyExtras() {
  if (!current.value || !extrasDirty.value) return;
  await run(
    api.setExtras(
      props.kind,
      current.value.id,
      selectedExtras.value,
      lifetime.signal,
    ),
  );
}

async function removeCurrent() {
  const item = current.value;
  if (!item || !canUninstall.value) return;
  const name = friendlyName(item.name);
  removeOpen.value = false;
  const settled = await run(
    api.remove(props.kind, item.id, keepConfig.value, lifetime.signal),
  );
  removeOpen.value = false;
  keepConfig.value = false;
  if (settled?.status !== "succeeded") return;
  const value = settled.result as
    | {
        package_removed?: boolean;
        config_removed?: unknown[];
        config_kept?: boolean;
      }
    | null
    | undefined;
  if (value?.package_removed === false) {
    notice.value = `${name}：扩展包仍被其他依赖使用，配置已保留。`;
  } else if (value?.config_kept) {
    notice.value = `${name}：已从扩展环境移除，配置已保留。`;
  } else {
    const count = value?.config_removed?.length ?? 0;
    notice.value =
      count > 0
        ? `${name}：已从扩展环境移除，并清理 ${count} 个配置入口。`
        : `${name}：已从扩展环境移除。`;
  }
  void router.push(path()).catch(() => undefined);
}

watch(current, (value) => {
  selectedExtras.value = value ? [...value.extras.selected] : [];
});

onMounted(() => {
  void refresh();
  void readStatus();
});
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <CollectionPane :selected="!!selectedId" :label="`${label}目录宽度`">
    <template #header="{ dual }">
      <div class="extension-heading">
        <div v-if="dual || !selectedId" class="section-toolbar">
          <Heading :level="1" variant="headline" size="large">{{
            label
          }}</Heading>
          <Toolbar aria-label="扩展操作">
            <Button variant="text" :disabled="busy" @click="checkUpdates"
              >检查更新</Button
            >
            <RouterLink
              :to="{ path: '/extensions/store', query: { kind } }"
              custom
              v-slot="{ href, navigate }"
            >
              <Button
                :href="href"
                :aria-label="`安装${label}`"
                @click="navigate"
                >安装</Button
              >
            </RouterLink>
            <Button variant="text" :disabled="busy" @click="installOpen = true"
              >其他来源</Button
            >
          </Toolbar>
        </div>
        <InlineMessage v-if="error" tone="error" announcement="polite">
          {{ error }}
          <template v-if="!items.length" #actions>
            <Button variant="text" @click="refresh">重试</Button>
          </template>
        </InlineMessage>
        <List v-if="hasEnvironmentIssues" aria-label="扩展环境状态">
          <ExpandableListItem v-model:open="environmentOpen">
            扩展环境
            <template #supporting-text
              >{{ environmentIssueCount }} 项需要检查</template
            >
            <template #items>
              <ListItem v-if="inventoryError" leading-type="icon">
                <template #leading><Icon name="error" /></template>
                扩展清单
                <template #supporting-text>{{ inventoryError }}</template>
                <template #trailing>
                  <Button variant="text" @click="readStatus">重试</Button>
                </template>
              </ListItem>
              <ListItem v-if="healthProblems.length" leading-type="icon">
                <template #leading><Icon name="warning" /></template>
                扩展环境
                <template #supporting-text>
                  <ul class="extension-environment-problems">
                    <li v-for="problem in healthProblems" :key="problem.code">
                      {{ problem.message }}
                    </li>
                  </ul>
                </template>
              </ListItem>
            </template>
          </ExpandableListItem>
        </List>
        <InlineMessage
          v-if="notice || restartNeeded"
          tone="info"
          announcement="polite"
        >
          {{ notice || "变更待重启" }}
          <template
            v-if="
              restartNeeded ||
              notice === '已保存，重启后生效' ||
              notice === '已恢复，重启后生效'
            "
            #actions
          >
            <Button variant="text" @click="restart.requestReview">重启</Button>
          </template>
        </InlineMessage>
      </div>
    </template>

    <template #directory="{ dual }">
      <div v-if="dependencyCount" class="filter-row">
        <FilterChip v-model:selected="dependenciesOnly"
          >依赖 {{ dependencyCount }}</FilterChip
        >
      </div>
      <LoadingIndicator
        v-if="loading && !items.length"
        :aria-label="`读取${label}`"
      />
      <List
        v-if="visibleItems.length"
        :variant="kind === 'plugin' ? 'segmented' : 'standard'"
        :aria-label="`${label}目录`"
      >
        <RouterLink
          v-for="item in visibleItems"
          :key="item.id"
          :to="path(item.id)"
          custom
          v-slot="{ href, navigate }"
        >
          <ListAction
            :href="href"
            :aria-current="current?.id === item.id ? 'page' : undefined"
            @click="navigate"
          >
            {{ friendlyName(item.name) }}
            <template v-if="item.version" #supporting-text>{{
              item.version
            }}</template>
            <template
              v-if="
                !dual ||
                item.runtime === 'failed' ||
                updateFor(item)?.status === 'available'
              "
              #trailing
            >
              <div class="extension-directory-trailing">
                <ChipSet
                  v-if="
                    item.runtime === 'failed' ||
                    updateFor(item)?.status === 'available'
                  "
                  vertical
                >
                  <Chip v-if="item.runtime === 'failed'">{{
                    runtimeText(item.runtime)
                  }}</Chip>
                  <Chip v-if="updateFor(item)?.status === 'available'"
                    >可更新</Chip
                  >
                </ChipSet>
                <Icon
                  v-if="!dual"
                  class="list-chevron"
                  name="chevron_right"
                  aria-hidden="true"
                />
              </div>
            </template>
          </ListAction>
        </RouterLink>
      </List>
      <EmptyState
        v-else-if="!loading && !error"
        :title="dependenciesOnly ? '暂无依赖' : `暂无${label}`"
        :heading-level="2"
        align="start"
      />
    </template>

    <template #detail="{ dual }">
      <RouterLink v-if="!dual" :to="path()" custom v-slot="{ href, navigate }">
        <Button
          variant="text"
          :href="href"
          :aria-label="`返回${label}列表`"
          @click="navigate"
        >
          <template #icon><Icon name="arrow_back" /></template>返回
        </Button>
      </RouterLink>
      <Heading
        v-if="!dual && selectedId && !current && (loading || error)"
        :level="1"
        variant="headline"
        size="small"
      >
        {{ label }}详情
      </Heading>
      <template v-if="current">
        <div class="section-toolbar">
          <Heading :level="dual ? 2 : 1" variant="headline" size="small">{{
            friendlyName(current.name)
          }}</Heading>
          <div
            v-if="
              canUninstall ||
              (canUpdate && updateFor(current)?.status === 'available')
            "
            class="filter-row"
          >
            <Button
              v-if="canUpdate && updateFor(current)?.status === 'available'"
              :disabled="busy"
              @click="updateCurrent"
              >更新</Button
            >
            <Button
              v-if="canUninstall"
              variant="outlined"
              :disabled="busy"
              @click="removeOpen = true"
              >卸载</Button
            >
          </div>
        </div>
        <Descriptions :items="packageFacts" :columns="2" />
        <InlineMessage v-if="updateFor(current)" tone="info">
          {{ updateText(updateFor(current)) }}
        </InlineMessage>
        <section v-if="current.variants.length" class="content-flow-small">
          <Heading :level="dual ? 3 : 2" variant="title" size="medium">
            {{ current.origin === "dependency" ? "配置入口" : "启动加载" }}
          </Heading>
          <ul class="extension-entries">
            <li
              v-for="variant in current.variants"
              :key="variant.id"
              class="extension-entry"
            >
              <div class="extension-entry-state">
                <Switch
                  v-if="canToggle"
                  :model-value="variant.enabled"
                  :disabled="busy"
                  :label="variant.name || variant.label"
                  @update:model-value="toggle(variant, $event)"
                />
                <span v-else>{{ variant.name || variant.label }}</span>
                <ChipSet class="extension-states">
                  <Chip v-if="!canToggle">{{
                    current.origin === "dependency"
                      ? "由父扩展加载"
                      : variant.enabled
                        ? "已启用"
                        : "已停用"
                  }}</Chip>
                  <Chip>{{ runtimeText(variant.runtime) }}</Chip>
                </ChipSet>
              </div>
              <div class="filter-row">
                <RouterLink
                  v-if="canConfigure"
                  :to="settingsPath(variant)"
                  custom
                  v-slot="{ href, navigate }"
                >
                  <Button
                    variant="text"
                    :href="href"
                    :aria-label="`设置 ${variant.name || variant.label}`"
                    @click="navigate"
                    >设置</Button
                  >
                </RouterLink>
              </div>
            </li>
          </ul>
        </section>
        <section
          v-if="current.extras.available.length && current.extras.editable"
          class="content-flow-small"
        >
          <Heading :level="dual ? 3 : 2" variant="title" size="medium"
            >可选功能</Heading
          >
          <Checkbox
            v-for="name in current.extras.available"
            :key="name"
            :model-value="selectedExtras.includes(name)"
            :disabled="busy"
            :label="friendlyName(name)"
            @update:model-value="toggleExtra(name, $event)"
          />
          <Button
            v-if="extrasDirty"
            variant="outlined"
            :disabled="busy"
            @click="applyExtras"
            >应用</Button
          >
        </section>
        <ChipSet v-else-if="current.extras.selected.length" label="可选功能">
          <Chip v-for="name in current.extras.selected" :key="name">{{
            friendlyName(name)
          }}</Chip>
        </ChipSet>
      </template>
      <LoadingIndicator
        v-else-if="loading && selectedId"
        :aria-label="`读取${label}详情`"
      />
      <EmptyState
        v-else-if="!error"
        :title="selectedId ? `未找到${label}` : `选择${label}`"
        :heading-level="dual ? 2 : 1"
        align="start"
      />
    </template>
  </CollectionPane>

  <InstallExtensionDialog
    v-model:open="installOpen"
    :kind="kind"
    @admitted="admitted"
  />
  <Dialog
    v-if="selectionOpen"
    v-model:open="selectionOpen"
    :title="`选择${label}入口`"
    :dismiss-on-escape="false"
    :dismiss-on-click-outside="false"
  >
    <div class="content-flow-small">
      <FormField label="入口" float-label="always" width="100%">
        <Select v-model="selectionModule" :options="selectionOptions" />
      </FormField>
      <InlineMessage v-if="selectionError" tone="error" announcement="polite">{{
        selectionError
      }}</InlineMessage>
    </div>
    <template #actions>
      <Button
        :disabled="selectionBusy || !selectionOptions.length"
        @click="selectEntry"
        >{{ selectionBusy ? "正在保存" : "启用" }}</Button
      >
    </template>
  </Dialog>
  <Dialog
    v-if="removeOpen"
    v-model:open="removeOpen"
    title="卸载扩展包"
    :description="`从扩展环境移除 ${current ? friendlyName(current.name) : ''}，重启后生效。`"
  >
    <Checkbox v-model="keepConfig" label="保留配置" />
    <template #actions>
      <Button variant="text" @click="removeOpen = false">取消</Button>
      <Button :disabled="busy" @click="removeCurrent">卸载</Button>
    </template>
  </Dialog>
</template>

<style scoped>
.extension-heading {
  display: grid;
  gap: var(--md-sys-spacing-12);
}
.extension-heading:empty {
  display: none;
}
.extension-directory-trailing {
  display: flex;
  align-items: center;
  gap: var(--md-sys-spacing-8);
}
.extension-entry {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
  padding-block: var(--md-sys-spacing-8);
  border-block-end: 1px solid var(--md-sys-color-outline-variant);
  overflow-wrap: anywhere;
}
.extension-entries {
  list-style: none;
  padding: 0;
  margin: 0;
}
.extension-environment-problems {
  margin: 0;
  padding-inline-start: var(--md-sys-spacing-20);
}
.extension-environment-problems li + li {
  margin-block-start: var(--md-sys-spacing-4);
}
.extension-entry-state {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
  min-inline-size: 0;
}
</style>
