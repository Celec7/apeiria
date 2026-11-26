<script setup lang="ts">
import { computed, nextTick, onMounted, onScopeDispose, ref, watch } from "vue";
import { useSettingsSession } from "@/shared/settings/session";
import { RouterLink, useRoute } from "vue-router";
import CollectionPane from "@/shared/components/CollectionPane.vue";
import { Chip } from "@/components/yam3x/chips";
import { Descriptions } from "@/components/yam3x/descriptions";
import { EmptyState } from "@/components/yam3x/empty-state";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Dialog } from "@/components/yam3x/dialog";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction } from "@/components/yam3x/list";
import { Select, type SelectOption } from "@/components/yam3x/select";
import { useApplication } from "@/shared/application";
import { useEditor } from "@/shared/drafts";
import { focusFirstInvalid } from "@/shared/lib/focus";
import { useRestart } from "@/shared/restart";
import { equal } from "@/shared/lib/equal";
import LocalEmbeddingSettings from "@/features/models/LocalEmbeddingSettings.vue";
import SupplierEditor from "@/features/models/SupplierEditor.vue";
import {
  createModelsApi,
  type ModelSettingsUpdate,
} from "@/features/models/api";
import { createModelsCatalogApi } from "@/features/models/catalogApi";
import {
  copySettings,
  emptySettings,
  type ModelSettings,
  type SettingsView,
  type SupplierPreset,
  type SupplierSettings,
} from "@/features/models/types";
import { HttpError } from "@/shared/http";

const app = useApplication();
const modelsApi = createModelsApi(app);
const catalogApi = createModelsCatalogApi(app);
const restart = useRestart();
const route = useRoute();
const selectedId = ref("");
const directoryOpen = ref(typeof route.query.supplier !== "string");
const presets = ref<SupplierPreset[]>([]);
const secretInputs = ref<Record<string, string>>({});
const clearedSecrets = ref(new Set<string>());
const presetError = ref("");
const tokenLimitError = ref("");
const removeOpen = ref(false);
const supplierEditor = ref<InstanceType<typeof SupplierEditor>>();
const showSupplierErrors = ref(false);
const directoryHeader = ref<HTMLElement>();
const lifetime = new AbortController();
let recoveredApplication = false;
const secretDirty = computed(
  () =>
    Object.values(secretInputs.value).some((value) => value.length > 0) ||
    clearedSecrets.value.size > 0,
);
const session = useSettingsSession<SettingsView, ModelSettings>({
  read: (signal) => modelsApi.readSettings(signal),
  save: async (value, expectedRevision, signal) => {
    const credentialUpdates: ModelSettingsUpdate["credential_updates"] = {};
    for (const [id, secret] of Object.entries(secretInputs.value))
      if (secret) credentialUpdates[id] = { action: "replace", secret };
    for (const id of clearedSecrets.value)
      credentialUpdates[id] = { action: "clear" };
    try {
      return await modelsApi.saveSettings(
        {
          expected_revision: expectedRevision,
          settings: value,
          credential_updates: credentialUpdates,
        },
        signal,
      );
    } catch (failure) {
      if (!isAppliedFalse(failure)) throw failure;
      try {
        const saved = await modelsApi.readSettings(signal);
        recoveredApplication = true;
        return saved;
      } catch {
        throw new HttpError(
          503,
          "设置已保存，应用状态未确认。请重新读取后核对。",
        );
      }
    }
  },
  clone: (value) => copySettings(value.settings),
  initialDraft: emptySettings,
  equal,
  revision: (value) => value.revision,
  saveNotice: (value) => {
    if (recoveredApplication) {
      recoveredApplication = false;
      return "设置已保存，但当前进程未应用。可再次点击“重新应用”或重启。";
    }
    return value.restart_required
      ? "模型设置已保存。"
      : value.applied
        ? "模型设置已保存并应用。"
        : "模型设置已保存。";
  },
  extraDirty: () => secretDirty.value,
  onAdopted: (value) => {
    secretInputs.value = {};
    tokenLimitError.value = "";
    showSupplierErrors.value = false;
    clearedSecrets.value = new Set();
    const requestedSupplier = route.query.supplier;
    selectedId.value =
      typeof requestedSupplier === "string" &&
      requestedSupplier in value.settings.suppliers
        ? requestedSupplier
        : selectedId.value in value.settings.suppliers
          ? selectedId.value
          : Object.keys(value.settings.suppliers)[0] || "";
  },
  readErrorMessage: "模型设置无法读取",
  saveErrorMessage: "设置保存结果未确认",
});
const {
  baseline,
  draft: draftSettings,
  dirty,
  loading,
  busy,
  error,
  notice,
  blocked,
  observed,
  load,
  save: saveSettings,
  reconcile,
  adoptObserved,
  rebase,
  discard: discardSettings,
} = session;
const settings = computed<ModelSettings>({
  get: () => draftSettings.value ?? emptySettings(),
  set: (value) => {
    draftSettings.value = value;
  },
});
const supplierIds = computed(() => Object.keys(settings.value.suppliers));
const returnTo = computed(() => {
  const value = route.query.returnTo;
  return typeof value === "string" &&
    [
      "/ai/settings/reply",
      "/ai/settings/groups",
      "/ai/settings/advanced",
    ].includes(value)
    ? value
    : undefined;
});
const selectedSupplier = computed(
  () => settings.value.suppliers[selectedId.value],
);
const supplierErrors = computed(() =>
  showSupplierErrors.value && selectedSupplier.value
    ? connectionErrors(selectedSupplier.value)
    : {},
);
const editableSupplier = computed<SupplierSettings>({
  get: () => selectedSupplier.value!,
  set: (supplier) => {
    settings.value.suppliers[selectedId.value] = supplier;
  },
});
const rerankModelId = computed({
  get: () =>
    settings.value.rerank.model
      ? JSON.stringify(settings.value.rerank.model)
      : "",
  set: (value: string | string[] | null) => {
    if (typeof value !== "string" || !value) {
      settings.value.rerank.model = null;
      return;
    }
    try {
      const parsed = JSON.parse(value) as {
        supplier?: unknown;
        model?: unknown;
      };
      settings.value.rerank.model =
        typeof parsed.supplier === "string" && typeof parsed.model === "string"
          ? { supplier: parsed.supplier, model: parsed.model }
          : null;
    } catch {
      settings.value.rerank.model = null;
    }
  },
});
const rerankOptions = computed<SelectOption[]>(() => [
  { value: "", label: "未选择" },
  ...Object.entries(settings.value.suppliers).flatMap(
    ([supplierId, supplier]) =>
      Object.entries(supplier.models).map(([modelKey, model]) => ({
        value: JSON.stringify({ supplier: supplierId, model: modelKey }),
        label: `${supplier.name} / ${model.id}`,
        disabled:
          !supplier.enabled || !model.enabled || !supplier.rerank_endpoint,
      })),
  ),
]);
const hasRerankChoices = computed(() =>
  rerankOptions.value.some((option) => option.value && !option.disabled),
);
const enabledModelCount = computed(() =>
  Object.values(settings.value.suppliers).reduce(
    (total, supplier) =>
      total +
      (supplier.enabled
        ? Object.values(supplier.models).filter((model) => model.enabled).length
        : 0),
    0,
  ),
);
const serviceOff = computed(
  () => enabledModelCount.value > 0 && !settings.value.enabled,
);
function supplierDirty(id: string): boolean {
  const saved = baseline.value?.settings.suppliers[id];
  return !saved || !equal(settings.value.suppliers[id], saved);
}
const runningEnablement = computed(() =>
  baseline.value?.running_enabled === null ||
  baseline.value?.running_enabled === undefined
    ? "状态暂不可核对"
    : `模型服务${baseline.value.running_enabled ? "已启用" : "已关闭"}`,
);
const canApply = computed(
  () =>
    !!baseline.value &&
    (dirty.value ||
      (!baseline.value.applied && !baseline.value.restart_required)) &&
    !blocked.value,
);
const canDiscard = computed(() => dirty.value && !busy.value && !blocked.value);

function isAppliedFalse(failure: unknown): failure is HttpError {
  return (
    failure instanceof HttpError &&
    failure.status === 503 &&
    typeof failure.detail === "object" &&
    failure.detail !== null &&
    "applied" in failure.detail &&
    failure.detail.applied === false
  );
}
const canReadSupplier = computed(() => {
  const saved = baseline.value?.settings.suppliers[selectedId.value];
  const current = selectedSupplier.value;
  return (
    !!saved &&
    !!current &&
    equal(saved, current) &&
    !secretInputs.value[selectedId.value]?.trim() &&
    !clearedSecrets.value.has(selectedId.value)
  );
});
const canTestModels = computed(
  () =>
    !!baseline.value?.applied &&
    baseline.value.running_enabled === true &&
    baseline.value.settings.enabled &&
    !dirty.value &&
    !!selectedSupplier.value?.enabled,
);
const canPrepareEmbedding = computed(
  () =>
    !!baseline.value?.applied &&
    baseline.value.running_enabled === true &&
    settings.value.enabled &&
    settings.value.embedding.enabled &&
    !!settings.value.embedding.model &&
    !dirty.value &&
    !busy.value,
);

watch(supplierIds, (ids) => {
  if (!ids.includes(selectedId.value)) selectedId.value = ids[0] || "";
});

async function loadPresets() {
  try {
    presets.value = await catalogApi.readPresets(lifetime.signal);
    presetError.value = "";
  } catch (failure) {
    if (!lifetime.signal.aborted)
      presetError.value =
        failure instanceof Error ? failure.message : "连接模板无法读取";
  }
}

function nextSupplierId(seed: string) {
  const base =
    seed
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_.-]+/g, "-")
      .slice(0, 110) || "supplier";
  let value = base;
  let suffix = 2;
  while (settings.value.suppliers[value]) value = `${base}-${suffix++}`;
  return value;
}

function focusSupplierName() {
  requestAnimationFrame(() => supplierEditor.value?.focusName());
}

function addSupplier() {
  const id = nextSupplierId(`custom-${crypto.randomUUID().slice(0, 8)}`);
  settings.value.suppliers[id] = {
    name: "新供应商",
    base_url: "",
    protocol: "chat_completions",
    rerank_endpoint: null,
    enabled: true,
    models: {},
  };
  selectedId.value = id;
  directoryOpen.value = false;
  error.value = "";
  notice.value = "";
  focusSupplierName();
}

function openSupplier(id: string, dual: boolean) {
  selectedId.value = id;
  directoryOpen.value = false;
  if (!dual) focusSupplierName();
}

function showDirectory() {
  directoryOpen.value = true;
  requestAnimationFrame(() => directoryHeader.value?.focus());
}

function changeSecret(value: string) {
  secretInputs.value[selectedId.value] = value;
  if (value) clearedSecrets.value.delete(selectedId.value);
}

function clearSecret() {
  secretInputs.value[selectedId.value] = "";
  clearedSecrets.value.add(selectedId.value);
}

function restoreSecret() {
  clearedSecrets.value.delete(selectedId.value);
}

function presetApplied() {
  notice.value = "已填入模板";
  error.value = "";
}

async function enableService() {
  if (busy.value) return;
  settings.value.enabled = true;
  await save();
}

function newModelKey(supplier: SupplierSettings, id: string): string {
  if (id.length <= 256 && !supplier.models[id]) return id;
  let index = 1;
  while (supplier.models[`model-${index}`]) index++;
  return `model-${index}`;
}

function addModels(ids: string[]) {
  const supplier = selectedSupplier.value;
  if (!supplier) return;
  const currentIds = new Set(
    Object.values(supplier.models).map((item) => item.id),
  );
  for (const id of ids) {
    if (currentIds.has(id)) continue;
    const key = newModelKey(supplier, id);
    supplier.models[key] = { id, enabled: true, pricing_currency: "USD" };
    currentIds.add(id);
  }
  error.value = "";
  notice.value = `已添加 ${ids.length} 个模型`;
}

function removeSupplier() {
  if (!selectedSupplier.value) return;
  delete settings.value.suppliers[selectedId.value];
  delete secretInputs.value[selectedId.value];
  clearedSecrets.value.delete(selectedId.value);
  selectedId.value = "";
  removeOpen.value = false;
  notice.value = "移除待保存";
}

function connectionErrors(supplier: SupplierSettings) {
  const errors: Partial<Record<"name" | "base_url", string>> = {};
  if (!supplier.name.trim()) errors.name = "请输入名称";
  try {
    const url = new URL(supplier.base_url);
    if (!["http:", "https:"].includes(url.protocol) || !url.hostname)
      errors.base_url = "请输入有效的 HTTP(S) 地址";
    else if (url.username || url.password || url.search || url.hash)
      errors.base_url = "地址不能包含凭据、查询或片段";
  } catch {
    errors.base_url = "请输入有效的 HTTP(S) 地址";
  }
  return errors;
}

function validate() {
  if (tokenLimitError.value) return tokenLimitError.value;
  if (settings.value.embedding.enabled && !settings.value.embedding.model)
    return "启用本地语义检索前，请选择一个模型。";
  if (settings.value.rerank.enabled && !settings.value.rerank.model)
    return "启用远端 Rerank 前，请选择一个模型。";
  if (settings.value.rerank.model) {
    const supplier =
      settings.value.suppliers[settings.value.rerank.model.supplier];
    if (!supplier?.rerank_endpoint)
      return "所选 Rerank 供应商需要配置兼容端点。";
  }
  for (const [id, supplier] of Object.entries(settings.value.suppliers)) {
    const errors = connectionErrors(supplier);
    if (errors.name) return { id, field: "name" } as const;
    if (errors.base_url) return { id, field: "base_url" } as const;
    for (const model of Object.values(supplier.models))
      if (!model.id.trim()) return `供应商 ${supplier.name} 有空模型 ID。`;
  }
}

async function save(): Promise<boolean> {
  if (!baseline.value || busy.value || blocked.value) return false;
  if (!dirty.value && baseline.value.applied) return true;
  const invalid = validate();
  if (invalid) {
    notice.value = "";
    if (typeof invalid === "string") {
      error.value = invalid;
      void focusFirstInvalid();
    } else {
      error.value = "";
      showSupplierErrors.value = true;
      selectedId.value = invalid.id;
      directoryOpen.value = false;
      await nextTick();
      supplierEditor.value?.focusField(invalid.field);
    }
    return false;
  }
  return saveSettings(
    !dirty.value && !baseline.value.applied && !baseline.value.restart_required,
  );
}

function retry() {
  if (baseline.value) void reconcile();
  else void load();
}

function discardChanges() {
  if (!canDiscard.value) return;
  discardSettings();
  secretInputs.value = {};
  clearedSecrets.value = new Set();
  notice.value = "已放弃修改";
}

useEditor({
  title: "模型设置",
  dirty: () => dirty.value,
  save,
  discard: discardChanges,
});

onMounted(() => {
  void load();
  void loadPresets();
});
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <div class="models-workspace">
    <div class="content-flow-small">
      <LoadingIndicator v-if="loading" aria-label="读取模型设置" />
      <InlineMessage
        v-if="error && !blocked && !observed"
        tone="error"
        announcement="polite"
        data-error-summary
        tabindex="-1"
      >
        {{ error }}
        <template v-if="!baseline" #actions>
          <Button variant="text" :disabled="busy" @click="retry">重试</Button>
        </template>
      </InlineMessage>
      <InlineMessage
        v-if="blocked || observed"
        tone="warning"
        announcement="polite"
      >
        {{ error || "文件版本已变更" }}
        <template #actions>
          <Button
            v-if="!observed"
            variant="text"
            :disabled="busy"
            @click="reconcile"
            >读取版本</Button
          >
          <template v-else>
            <Button variant="outlined" :disabled="busy" @click="adoptObserved"
              >采用文件</Button
            >
            <Button variant="text" :disabled="busy" @click="rebase"
              >保留草稿</Button
            >
          </template>
        </template>
      </InlineMessage>
      <InlineMessage v-if="notice" tone="info" announcement="polite">{{
        notice
      }}</InlineMessage>
      <InlineMessage
        v-if="presetError && supplierIds.length"
        tone="warning"
        announcement="polite"
        >连接模板不可用</InlineMessage
      >
      <header v-if="baseline" class="models-service section-toolbar">
        <Checkbox
          v-model="settings.enabled"
          label="启用模型服务"
          :disabled="busy"
        />
        <div v-if="returnTo || canDiscard || canApply" class="filter-row">
          <RouterLink
            v-if="returnTo"
            :to="returnTo"
            custom
            v-slot="{ href, navigate }"
          >
            <Button variant="text" :href="href" @click="navigate"
              >返回设置</Button
            >
          </RouterLink>
          <Button v-if="canDiscard" variant="text" @click="discardChanges"
            >放弃修改</Button
          >
          <Button v-if="canApply" :disabled="busy" @click="save()">
            {{ busy ? "保存中" : dirty ? "保存设置" : "应用设置" }}
          </Button>
        </div>
      </header>
      <InlineMessage
        v-if="baseline?.restart_required"
        tone="warning"
        announcement="polite"
        title="模型服务待重启"
      >
        <Descriptions
          :columns="2"
          :items="[
            {
              key: 'saved',
              label: '已保存',
              value: baseline.settings.enabled ? '启用' : '关闭',
            },
            { key: 'running', label: '当前进程', value: runningEnablement },
          ]"
        />
        <template v-if="!dirty" #actions
          ><Button @click="restart.requestReview">重启</Button></template
        >
      </InlineMessage>
      <InlineMessage
        v-else-if="serviceOff && !dirty"
        tone="warning"
        announcement="polite"
      >
        模型服务未启用
        <template v-if="!canApply" #actions>
          <Button :disabled="busy" @click="enableService">启用保存</Button>
        </template>
      </InlineMessage>
      <InlineMessage
        v-else-if="baseline && !baseline.applied"
        tone="warning"
        announcement="polite"
        >当前进程未应用</InlineMessage
      >
    </div>

    <EmptyState
      v-if="baseline && !supplierIds.length"
      class="models-supplier-empty"
      icon="cable"
      context="page"
      title="暂无供应商"
      :heading-level="2"
    >
      <template #actions>
        <Button :disabled="busy" aria-label="添加供应商" @click="addSupplier">
          <template #icon><Icon name="add" /></template>添加
        </Button>
      </template>
    </EmptyState>

    <CollectionPane
      v-if="baseline && supplierIds.length"
      :selected="!!selectedSupplier && !directoryOpen"
      label="供应商目录宽度"
    >
      <template #directory="{ dual }">
        <header ref="directoryHeader" class="section-toolbar" tabindex="-1">
          <Heading :level="2" variant="title" size="medium">供应商</Heading>
          <Button
            variant="filled-tonal"
            :disabled="busy"
            aria-label="添加供应商"
            @click="addSupplier"
          >
            <template #icon><Icon name="add" /></template>添加
          </Button>
        </header>
        <List aria-label="供应商">
          <ListAction
            v-for="id in supplierIds"
            :key="id"
            :aria-current="id === selectedId ? 'page' : undefined"
            @click="openSupplier(id, dual)"
          >
            {{ settings.suppliers[id].name || id }}
            <template #trailing>
              <Chip>{{
                supplierDirty(id)
                  ? "待保存"
                  : settings.suppliers[id].enabled
                    ? "已启用"
                    : "已停用"
              }}</Chip>
            </template>
          </ListAction>
        </List>
      </template>
      <template #detail="{ dual }">
        <Button
          v-if="!dual"
          class="models-back"
          variant="text"
          aria-label="返回供应商列表"
          @click="showDirectory"
        >
          <template #icon><Icon name="arrow_back" /></template>返回
        </Button>
        <SupplierEditor
          v-if="selectedSupplier && baseline"
          ref="supplierEditor"
          v-model:supplier="editableSupplier"
          :supplier-id="selectedId"
          :presets="presets"
          :credential-configured="baseline.credentials[selectedId] ?? false"
          :secret="secretInputs[selectedId] || ''"
          :credential-cleared="clearedSecrets.has(selectedId)"
          :busy="busy"
          :can-read-supplier="canReadSupplier"
          :can-test="canTestModels"
          :connection-errors="supplierErrors"
          @update:secret="changeSecret"
          @clear-secret="clearSecret"
          @restore-secret="restoreSecret"
          @preset-applied="presetApplied"
          @token-limit-error="tokenLimitError = $event"
          @add-models="addModels"
          @remove-supplier="removeOpen = true"
        />
      </template>
    </CollectionPane>

    <section
      v-if="baseline"
      class="models-options"
      aria-labelledby="models-options-heading"
    >
      <Heading
        id="models-options-heading"
        :level="2"
        variant="title"
        size="medium"
      >
        检索与调用
      </Heading>
      <details class="models-option">
        <summary class="type-title-small">
          <Icon name="search" aria-hidden="true" />
          <span class="models-option-title">本地语义检索</span>
          <Chip class="models-option-status">{{
            settings.embedding.enabled ? "已启用" : "已停用"
          }}</Chip>
          <Icon
            class="models-option-chevron"
            name="expand_more"
            aria-hidden="true"
          />
        </summary>
        <LocalEmbeddingSettings
          class="models-option-body"
          v-model:settings="settings.embedding"
          :busy="busy"
          :can-prepare="canPrepareEmbedding"
        />
      </details>

      <details class="models-option">
        <summary class="type-title-small">
          <Icon name="view_list" aria-hidden="true" />
          <span class="models-option-title">远端结果重排</span>
          <Chip class="models-option-status">{{
            settings.rerank.enabled ? "已启用" : "已停用"
          }}</Chip>
          <Icon
            class="models-option-chevron"
            name="expand_more"
            aria-hidden="true"
          />
        </summary>
        <div class="models-option-body content-flow-small">
          <Checkbox
            v-model="settings.rerank.enabled"
            label="启用结果重排"
            :disabled="busy"
          />
          <FormField
            v-if="rerankModelId || hasRerankChoices"
            float-label="always"
            label="重排模型"
            width="100%"
          >
            <Select
              v-model="rerankModelId"
              :options="rerankOptions"
              searchable
              :disabled="busy"
            />
          </FormField>
          <p v-else class="type-body-medium">暂无可用重排模型</p>
        </div>
      </details>

      <details class="models-option">
        <summary class="type-title-small">
          <Icon name="tune" aria-hidden="true" />
          <span class="models-option-title">调用设置</span>
          <Icon
            class="models-option-chevron"
            name="expand_more"
            aria-hidden="true"
          />
        </summary>
        <div class="models-option-body models-call-fields">
          <FormField float-label="always" label="额外重试次数" width="100%">
            <input
              v-model.number="settings.retries"
              name="retries"
              type="number"
              min="0"
              max="5"
              :disabled="busy"
            />
          </FormField>
          <FormField
            float-label="always"
            label="重试等待上限（秒）"
            width="100%"
          >
            <input
              v-model.number="settings.retry_wait"
              name="retry-wait"
              type="number"
              min="0"
              max="300"
              :disabled="busy"
            />
          </FormField>
          <FormField
            float-label="always"
            label="关闭等待上限（秒）"
            width="100%"
          >
            <input
              v-model.number="settings.shutdown_timeout"
              name="shutdown-timeout"
              type="number"
              min="1"
              max="300"
              :disabled="busy"
            />
          </FormField>
          <FormField float-label="always" label="调用明细保留天数" width="100%">
            <input
              v-model.number="settings.detail_retention_days"
              name="detail-retention-days"
              type="number"
              min="1"
              max="3650"
              :disabled="busy"
            />
          </FormField>
        </div>
      </details>
    </section>
  </div>
  <Dialog
    v-model:open="removeOpen"
    title="移除供应商？"
    description="保存后移除供应商及其模型。密钥会保留。"
  >
    <template #actions>
      <Button variant="text" @click="removeOpen = false">取消</Button>
      <Button @click="removeSupplier">移除</Button>
    </template>
  </Dialog>
</template>

<style scoped>
.models-workspace {
  display: grid;
  gap: var(--md-sys-spacing-32);
  inline-size: 100%;
  max-inline-size: 72rem;
  min-inline-size: 0;
}
.models-service {
  padding: var(--md-sys-spacing-4) var(--md-sys-spacing-16);
  border-radius: var(--md-sys-shape-corner-large);
  background: var(--md-sys-color-surface-container-low);
}
.models-supplier-empty {
  padding-block: var(--md-sys-spacing-32);
  border: 1px solid var(--md-sys-color-outline-variant);
  border-radius: var(--md-sys-shape-corner-extra-large);
  --yam3x-empty-state-illustration-color: var(--md-sys-color-primary);
}
.models-back {
  justify-self: start;
}
.models-options {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  max-inline-size: 52rem;
  min-inline-size: 0;
}
.models-options > :first-child {
  margin-block-end: var(--md-sys-spacing-8);
}
.models-option {
  border-block-end: 1px solid var(--md-sys-color-outline-variant);
}
.models-option > summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--md-sys-spacing-12);
  min-block-size: 48px;
  padding-block: var(--md-sys-spacing-8);
  padding-inline: var(--md-sys-spacing-12);
  border-radius: var(--md-sys-shape-corner-medium);
  cursor: pointer;
  list-style: none;
}
.models-option > summary::-webkit-details-marker {
  display: none;
}
.models-option > summary:hover,
.models-option[open] > summary {
  background: var(--md-sys-color-surface-container-low);
}
.models-option-title {
  flex: 1;
  min-inline-size: 0;
}
.models-option[open] .models-option-status {
  display: none;
}
.models-option[open] .models-option-chevron {
  rotate: 180deg;
}
.models-option-body {
  max-inline-size: 42rem;
  padding: var(--md-sys-spacing-8) var(--md-sys-spacing-12)
    var(--md-sys-spacing-16);
}
.models-call-fields {
  display: grid;
  gap: var(--md-sys-spacing-16);
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
  padding-block-start: var(--md-sys-spacing-20);
}
</style>
