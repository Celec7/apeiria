<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { Button } from "@/components/yam3x/button";
import { Dialog } from "@/components/yam3x/dialog";
import { FormField } from "@/components/yam3x/form-field";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { ListOption, SelectionList } from "@/components/yam3x/list";
import { createModelsCatalogApi } from "@/features/models/catalogApi";
import type { CatalogEntry, CatalogPage, Protocol } from "./types";

const props = defineProps<{
  supplierId: string;
  protocol: Protocol;
  existingIds: string[];
  canReadSupplier: boolean;
}>();
const open = defineModel<boolean>("open", { default: false });
const emit = defineEmits<{ add: [modelIds: string[]] }>();
const app = useApplication();
const catalogApi = createModelsCatalogApi(app);
interface Candidate {
  id: string;
  name: string;
  supplier: string;
  identity: string;
}

const query = ref("");
const appliedQuery = ref("");
const offset = ref(0);
const page = ref<CatalogPage>();
const liveModels = ref<Candidate[]>([]);
const selected = ref<Record<string, Candidate>>({});
const selectedKeys = computed({
  get: () => Object.keys(selected.value),
  set: (values: string[]) => {
    const next = { ...selected.value };
    for (const item of selectable.value) {
      if (values.includes(item.identity)) next[item.identity] = item;
      else delete next[item.identity];
    }
    selected.value = next;
  },
});
const manualId = ref("");
const busy = ref(false);
const readingLive = ref(false);
const refreshing = ref(false);
const error = ref("");
const liveMessage = ref("");
const lifetime = new AbortController();
const pageSize = 40;
const selectable = computed(() => {
  const catalog = (page.value?.items || []).map(toCandidate);
  const merged = new Map<string, Candidate>();
  for (const candidate of [...catalog, ...liveModels.value]) {
    if (!merged.has(candidate.id)) merged.set(candidate.id, candidate);
  }
  return [...merged.values()].filter(
    (item) => !props.existingIds.includes(item.id),
  );
});
const chosen = computed(() => Object.values(selected.value));
const canNext = computed(
  () => offset.value + pageSize < (page.value?.total || 0),
);

watch(open, (value) => {
  if (!value) return;
  query.value = "";
  appliedQuery.value = "";
  offset.value = 0;
  page.value = undefined;
  liveModels.value = [];
  selected.value = {};
  manualId.value = "";
  liveMessage.value = "";
  void readCatalog(0);
});

function toCandidate(entry: CatalogEntry): Candidate {
  return {
    id: entry.model_id,
    name: entry.model_name,
    supplier: entry.supplier_name,
    identity: `catalog:${entry.supplier_id}:${entry.model_id}`,
  };
}

async function readCatalog(pageOffset = 0) {
  if (busy.value || lifetime.signal.aborted) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await catalogApi.readCatalog(
      {
        query: query.value.trim(),
        protocol: props.protocol,
        offset: pageOffset,
        limit: pageSize,
      },
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return;
    page.value = result;
    offset.value = result.offset;
    appliedQuery.value = query.value.trim();
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "模型候选无法读取";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

async function refreshCatalog() {
  if (refreshing.value || busy.value) return;
  refreshing.value = true;
  error.value = "";
  try {
    await catalogApi.refreshCatalog(lifetime.signal);
    if (!lifetime.signal.aborted) await readCatalog(0);
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "候选资料更新失败";
  } finally {
    if (!lifetime.signal.aborted) refreshing.value = false;
  }
}

async function readSupplierModels() {
  if (readingLive.value || busy.value || !props.canReadSupplier) return;
  readingLive.value = true;
  error.value = "";
  liveMessage.value = "";
  try {
    const result = await catalogApi.readSupplierModels(
      props.supplierId,
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return;
    if (result.status === "available") {
      liveModels.value = result.models.map((item) => ({
        ...item,
        supplier: "此连接",
        identity: `live:${item.id}`,
      }));
      liveMessage.value = `已读取 ${result.models.length} 个模型`;
    } else if (result.status === "empty") {
      liveModels.value = [];
      liveMessage.value = "此连接返回了空模型列表；可以手动输入模型 ID。";
    } else if (result.status === "unsupported") {
      liveModels.value = [];
      liveMessage.value = "此连接不提供模型列表；可以手动输入模型 ID。";
    } else {
      liveModels.value = [];
      liveMessage.value = `读取失败（${result.error_code || "unknown"}），可检查地址、协议或密钥。`;
    }
  } catch (failure) {
    if (!lifetime.signal.aborted)
      liveMessage.value =
        failure instanceof Error ? failure.message : "读取失败";
  } finally {
    if (!lifetime.signal.aborted) readingLive.value = false;
  }
}

function addManual() {
  const id = manualId.value.trim();
  if (!id || props.existingIds.includes(id)) return;
  emit("add", [id]);
  open.value = false;
}

function addSelected() {
  const ids = [...new Set(chosen.value.map((item) => item.id))];
  if (!ids.length) return;
  emit("add", ids);
  open.value = false;
}
</script>

<template>
  <Dialog v-model:open="open" title="添加模型">
    <div class="content-flow model-picker-body">
      <div class="section-toolbar">
        <FormField float-label="always" label="搜索模型" width="100%">
          <input
            v-model="query"
            type="search"
            name="model-query"
            autocomplete="off"
            spellcheck="false"
            maxlength="256"
            :disabled="busy || refreshing"
            @keydown.enter.prevent="readCatalog(0)"
          />
        </FormField>
        <Button
          variant="outlined"
          :disabled="busy || refreshing"
          @click="readCatalog(0)"
          >搜索</Button
        >
      </div>
      <div class="section-toolbar">
        <span class="type-body-medium color-on-surface-variant">
          公共目录（{{ page?.total ?? 0 }}）
        </span>
        <div class="action-row">
          <Button
            variant="text"
            v-if="canReadSupplier"
            :disabled="busy || readingLive"
            @click="readSupplierModels"
            >{{ readingLive ? "正在读取…" : "读取连接" }}</Button
          >
          <Button
            variant="text"
            :disabled="busy || refreshing"
            @click="refreshCatalog"
            >{{ refreshing ? "正在更新…" : "更新资料" }}</Button
          >
        </div>
      </div>
      <InlineMessage v-if="error" tone="error" announcement="polite">{{
        error
      }}</InlineMessage>
      <InlineMessage v-if="liveMessage" tone="info">{{
        liveMessage
      }}</InlineMessage>
      <p v-if="busy && !page" role="status" class="type-body-medium">
        正在读取候选…
      </p>
      <SelectionList
        v-if="selectable.length"
        v-model="selectedKeys"
        mode="multiple"
        label="可添加模型"
        class="model-picker-list"
      >
        <ListOption
          v-for="item in selectable"
          :key="item.identity"
          :value="item.identity"
          lines="two"
        >
          {{ item.name }}
          <template #supporting-text>
            <span class="preserved-text">
              {{ item.name !== item.id ? `${item.id} · ` : ""
              }}{{ item.supplier }}
            </span>
          </template>
        </ListOption>
      </SelectionList>
      <p v-else-if="page && !busy" class="type-body-medium">
        {{ appliedQuery ? "没有匹配的模型。" : "没有可添加的候选。" }}
      </p>
      <div v-if="page && page.total > pageSize" class="section-toolbar">
        <span class="type-body-medium">
          {{ offset + 1 }}–{{ Math.min(offset + pageSize, page.total) }} /
          {{ page.total }}
        </span>
        <div class="action-row">
          <Button
            variant="text"
            :disabled="busy || offset === 0"
            @click="readCatalog(Math.max(0, offset - pageSize))"
            >上一页</Button
          ><Button
            variant="text"
            :disabled="busy || !canNext"
            @click="readCatalog(offset + pageSize)"
            >下一页</Button
          >
        </div>
      </div>
      <div class="manual-model-field">
        <FormField float-label="always" label="手动添加模型 ID" width="100%">
          <input
            v-model="manualId"
            name="model-id"
            maxlength="512"
            autocomplete="off"
            autocapitalize="none"
            spellcheck="false"
            :disabled="busy"
            @keydown.enter.prevent="addManual"
          />
        </FormField>
        <Button
          variant="text"
          :disabled="!manualId.trim() || existingIds.includes(manualId.trim())"
          @click="addManual"
          >添加 ID</Button
        >
      </div>
    </div>
    <template #actions>
      <Button variant="text" @click="open = false">取消</Button>
      <Button variant="filled" :disabled="!chosen.length" @click="addSelected">
        添加所选{{ chosen.length ? `（${chosen.length}）` : "" }}
      </Button>
    </template>
  </Dialog>
</template>

<style scoped>
.model-picker-body {
  max-block-size: min(70dvh, 48rem);
  overflow: auto;
  padding-block-start: var(--md-sys-spacing-8);
}
.manual-model-field {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: var(--md-sys-spacing-8);
  padding-block-start: var(--md-sys-spacing-16);
  border-block-start: 1px solid var(--md-sys-color-outline-variant);
}
</style>
