<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useApplication } from "@/shared/application";
import { formatNumber } from "@/shared/lib/format";
import { Button } from "@/components/yam3x/button";
import {
  DateRangePicker,
  type DateRangeValue,
} from "@/components/yam3x/date-picker";
import { Dialog } from "@/components/yam3x/dialog";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListItem } from "@/components/yam3x/list";
import { Chip } from "@/components/yam3x/chips";
import { DataTable, type DataTableColumn } from "@/components/yam3x/data-table";
import { EmptyState } from "@/components/yam3x/empty-state";
import { Select, type SelectOption } from "@/components/yam3x/select";
import type { ModelSettings } from "@/features/models/types";
import { createModelsHistoryApi } from "@/features/models/historyApi";
import type {
  CallAttempt,
  CallDetail,
  CallStatus,
  CallSummary,
  DailyRecord,
} from "@/features/models/history";

const props = withDefaults(
  defineProps<{ settings: ModelSettings; active?: boolean }>(),
  {
    active: false,
  },
);
const emit = defineEmits<{ applied: [range: DateRangeValue] }>();
const app = useApplication();
const historyApi = createModelsHistoryApi(app);
const route = useRoute();
const router = useRouter();
const today = new Date().toISOString().slice(0, 10);
const thirtyDaysAgo = new Date(Date.now() - 29 * 86_400_000)
  .toISOString()
  .slice(0, 10);
const draftRange = ref<DateRangeValue>({ start: thirtyDaysAgo, end: today });
const appliedRange = ref<DateRangeValue>({ ...draftRange.value });
const supplier = ref("");
const status = ref<CallStatus | "">("");
const calls = ref<CallSummary[]>([]);
const callCursor = ref<{ startedAt: number; id: string }>();
const daily = ref<DailyRecord[]>([]);
const dailyTotal = ref(0);
const loading = ref(false);
const loadingMore = ref(false);
const error = ref("");
const callColumns: DataTableColumn<CallSummary>[] = [
  {
    id: "model",
    label: "模型",
    rowHeader: true,
    value: (row) => `${row.supplier} / ${row.model}`,
  },
  {
    id: "started",
    label: "时间",
    value: (row) => tableTimestamp(row.started_at_ms),
  },
  { id: "status", label: "状态", value: (row) => statusLabel(row.status) },
  { id: "caller", label: "调用方", value: (row) => row.caller },
  { id: "usage", label: "用量", value: (row) => usageLabel(row.usage) },
  {
    id: "cost",
    label: "费用",
    value: (row) =>
      costLabel(row.estimated_cost, row.cost_currency, row.cost_status),
  },
  { id: "elapsed", label: "耗时", value: (row) => elapsed(row) },
];
const dailyColumns: DataTableColumn<DailyRecord>[] = [
  { id: "day", label: "日期", value: (row) => row.day },
  {
    id: "model",
    label: "模型",
    rowHeader: true,
    value: (row) => `${row.supplier} / ${row.model}`,
  },
  { id: "caller", label: "调用方", value: (row) => row.caller },
  {
    id: "kind",
    label: "类型",
    value: (row) => (row.level === "attempt" ? "请求" : "调用"),
  },
  { id: "status", label: "状态", value: (row) => statusLabel(row.status) },
  { id: "count", label: "次数", numeric: true, value: (row) => row.count },
  { id: "cost", label: "费用", value: (row) => dailyCostLabel(row) },
  {
    id: "elapsed",
    label: "总耗时",
    numeric: true,
    value: (row) => `${row.elapsed_ms.toLocaleString("zh-CN")} ms`,
  },
];
function dailyKey(row: DailyRecord) {
  return JSON.stringify([
    row.day,
    row.supplier,
    row.model,
    row.caller,
    row.purpose,
    row.level,
    row.status,
  ]);
}
const detailOpen = ref(false);
const detailLoading = ref(false);
const detail = ref<CallDetail>();
const detailError = ref("");
const lifetime = new AbortController();
let generation = 0;
let detailGeneration = 0;
let detailRead: AbortController | undefined;

const selectedCallId = computed(() => {
  const value = route.query.call_id;
  return typeof value === "string" && value.length <= 128 ? value : "";
});
const returnTo = computed(() => {
  const value = route.query.returnTo;
  return typeof value === "string" && /^\/ai\/records(?:\/|$)/.test(value)
    ? value
    : "";
});

const suppliers = computed<SelectOption[]>(() => [
  { value: "", label: "全部供应商" },
  ...Object.entries(props.settings.suppliers).map(([id, value]) => ({
    value: id,
    label: value.name || id,
  })),
]);
const statuses: SelectOption[] = [
  { value: "", label: "全部状态" },
  { value: "complete", label: "完成" },
  { value: "truncated", label: "截断" },
  { value: "filtered", label: "过滤" },
  { value: "failed", label: "失败" },
  { value: "cancelled", label: "已取消" },
  { value: "interrupted", label: "中断" },
  { value: "running", label: "运行中" },
];
const hasMoreDaily = computed(() => daily.value.length < dailyTotal.value);

function statusLabel(value: CallStatus): string {
  return statuses.find((item) => item.value === value)?.label ?? value;
}

function timestamp(value: number | null): string {
  if (value === null) return "未结束";
  return new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "medium",
  }).format(value);
}

function tableTimestamp(value: number | null): string {
  if (value === null) return "未结束";
  const date = new Date(value);
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  const hours = String(date.getHours()).padStart(2, "0");
  const minutes = String(date.getMinutes()).padStart(2, "0");
  return `${month}-${day} ${hours}:${minutes}`;
}

function elapsed(call: CallSummary | CallAttempt): string {
  if (call.ended_at_ms === null) return "进行中";
  return `${Math.max(0, call.ended_at_ms - call.started_at_ms).toLocaleString("zh-CN")} ms`;
}

function usageLabel(value: CallSummary["usage"]): string {
  const input =
    value.input_tokens === null ? "?" : formatNumber(value.input_tokens);
  const output =
    value.output_tokens === null ? "?" : formatNumber(value.output_tokens);
  return `输入 ${input}，输出 ${output} tokens`;
}

function costLabel(
  amount: string | null,
  currency: string | null,
  completeness: CallSummary["cost_status"],
): string {
  if (amount === null)
    return completeness === "unknown" ? "费用未知" : "费用未完整";
  const suffix = completeness === "complete" ? "" : "（部分估算）";
  return `${currency ?? "未知币种"} ${amount}${suffix}`;
}

function dailyCostLabel(record: DailyRecord): string {
  const entries = Object.entries(record.cost);
  if (!entries.length) return "无费用估算";
  return entries
    .map(([currency, value]) => {
      const amount = value.amount === "0" ? "0" : value.amount;
      const statusCount = [
        value.partial ? `${value.partial} 部分` : "",
        value.unknown ? `${value.unknown} 未知` : "",
      ].filter(Boolean);
      return `${currency} ${amount}${statusCount.length ? `（${statusCount.join("、")}）` : ""}`;
    })
    .join("；");
}

async function readCalls(current: number, append = false): Promise<void> {
  try {
    const page = await historyApi.readCalls(
      {
        startDay: appliedRange.value.start || undefined,
        endDay: appliedRange.value.end || undefined,
        supplier: supplier.value || undefined,
        status: status.value,
        limit: 50,
        before:
          append && callCursor.value
            ? {
                startedAtMs: callCursor.value.startedAt,
                id: callCursor.value.id,
              }
            : undefined,
      },
      lifetime.signal,
    );
    if (lifetime.signal.aborted || current !== generation) return;
    calls.value = append ? [...calls.value, ...page.items] : page.items;
    callCursor.value =
      page.next_started_at_ms !== null && page.next_id
        ? { startedAt: page.next_started_at_ms, id: page.next_id }
        : undefined;
  } catch (failure) {
    if (!lifetime.signal.aborted && current === generation)
      error.value =
        failure instanceof Error ? failure.message : "调用记录无法读取";
  }
}

async function readDaily(
  current: number,
  offset = 0,
  append = false,
): Promise<void> {
  try {
    const page = await historyApi.readDaily(
      {
        startDay: appliedRange.value.start || thirtyDaysAgo,
        endDay: appliedRange.value.end || today,
        supplier: supplier.value || undefined,
        status: status.value,
        limit: 50,
        offset,
      },
      lifetime.signal,
    );
    if (lifetime.signal.aborted || current !== generation) return;
    daily.value = append ? [...daily.value, ...page.items] : page.items;
    dailyTotal.value = page.total;
  } catch (failure) {
    if (!lifetime.signal.aborted && current === generation)
      error.value =
        failure instanceof Error ? failure.message : "日统计无法读取";
  }
}

async function applyFilters(): Promise<void> {
  if (!draftRange.value.start || !draftRange.value.end) {
    error.value = "请选择完整的日期范围。";
    return;
  }
  appliedRange.value = { ...draftRange.value };
  emit("applied", { ...appliedRange.value });
  await refresh();
}

async function refresh(): Promise<void> {
  const current = ++generation;
  loading.value = true;
  error.value = "";
  calls.value = [];
  callCursor.value = undefined;
  daily.value = [];
  dailyTotal.value = 0;
  await Promise.all([readCalls(current), readDaily(current)]);
  if (current === generation) loading.value = false;
}

async function loadMoreCalls(): Promise<void> {
  if (!callCursor.value || loadingMore.value) return;
  loadingMore.value = true;
  await readCalls(generation, true);
  loadingMore.value = false;
}

async function loadMoreDaily(): Promise<void> {
  if (!hasMoreDaily.value || loadingMore.value) return;
  loadingMore.value = true;
  await readDaily(generation, daily.value.length, true);
  loadingMore.value = false;
}

async function readDetail(id: string): Promise<void> {
  detailRead?.abort();
  const controller = new AbortController();
  detailRead = controller;
  const current = ++detailGeneration;
  detail.value = undefined;
  detailError.value = "";
  detailOpen.value = true;
  detailLoading.value = true;
  try {
    const value = await historyApi.readCall(id, controller.signal);
    if (
      !lifetime.signal.aborted &&
      !controller.signal.aborted &&
      current === detailGeneration &&
      selectedCallId.value === id
    )
      detail.value = value;
  } catch {
    if (
      !lifetime.signal.aborted &&
      !controller.signal.aborted &&
      current === detailGeneration
    )
      detailError.value = "调用详情无法读取。请从原记录重新打开。";
  } finally {
    if (
      !lifetime.signal.aborted &&
      !controller.signal.aborted &&
      current === detailGeneration
    )
      detailLoading.value = false;
  }
}

function openDetail(call: CallSummary): void {
  void router
    .push({
      path: route.path,
      query: { ...route.query, call_id: call.id },
    })
    .catch(() => undefined);
}

function clearCallQuery(): void {
  const query = { ...route.query };
  delete query.call_id;
  void router.replace({ path: route.path, query }).catch(() => undefined);
}

watch(
  selectedCallId,
  (id) => {
    if (id) void readDetail(id);
    else {
      detailRead?.abort();
      detailGeneration++;
      detailOpen.value = false;
      detail.value = undefined;
      detailError.value = "";
      detailLoading.value = false;
    }
  },
  { immediate: true },
);
watch(detailOpen, (open) => {
  if (!open && selectedCallId.value) clearCallQuery();
});

/* Keep the selected call addressable for the execution record that opened it. */
watch(
  () => route.query.returnTo,
  () => {
    if (route.query.call_id && !returnTo.value) clearCallQuery();
  },
);

watch(
  () => props.active,
  (active) => {
    if (active && !calls.value.length && !daily.value.length) void refresh();
  },
  { immediate: true },
);
onScopeDispose(() => {
  generation++;
  detailGeneration++;
  detailRead?.abort();
  lifetime.abort();
});
</script>

<template>
  <section class="models-history content-flow">
    <form
      class="models-history-filters"
      aria-label="筛选模型记录"
      @submit.prevent="applyFilters"
    >
      <DateRangePicker
        v-model="draftRange"
        mode="auto"
        locale="zh-CN"
        label="日期范围"
        start-date-label="开始日期"
        end-date-label="结束日期"
      />
      <FormField float-label="always" label="供应商" width="100%">
        <Select v-model="supplier" :options="suppliers" searchable />
      </FormField>
      <FormField float-label="always" label="调用状态" width="100%">
        <Select v-model="status" :options="statuses" />
      </FormField>
      <div class="models-history-submit">
        <Button type="submit" variant="filled" :disabled="loading">
          应用筛选
        </Button>
      </div>
    </form>

    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <p v-if="loading" role="status" class="type-body-medium">正在读取记录…</p>

    <section class="models-history-section content-flow-small">
      <DataTable
        v-if="calls.length"
        caption="调用记录"
        :columns="callColumns"
        :rows="calls"
        :row-key="(row) => row.id"
      >
        <template #cell-model="{ row, value }">
          <Button variant="text" @click="openDetail(row)">{{ value }}</Button>
        </template>
        <template #cell-started="{ value }">
          <span class="models-history-time">{{ value }}</span>
        </template>
        <template #cell-status="{ value }"
          ><Chip>{{ value }}</Chip></template
        >
      </DataTable>
      <EmptyState
        v-else-if="!loading"
        title="无匹配调用"
        :heading-level="3"
        align="start"
      />
      <Button
        v-if="callCursor"
        variant="text"
        :disabled="loadingMore"
        @click="loadMoreCalls"
      >
        {{ loadingMore ? "正在读取…" : "更早调用" }}
      </Button>
    </section>

    <section class="models-history-section content-flow-small">
      <DataTable
        v-if="daily.length"
        caption="每日费用与用量（UTC）"
        :columns="dailyColumns"
        :rows="daily"
        :row-key="dailyKey"
      >
        <template #cell-status="{ value }"
          ><Chip>{{ value }}</Chip></template
        >
      </DataTable>
      <EmptyState
        v-else-if="!loading"
        title="暂无日统计"
        :heading-level="3"
        align="start"
      />
      <Button
        v-if="hasMoreDaily"
        variant="text"
        :disabled="loadingMore"
        @click="loadMoreDaily"
      >
        {{ loadingMore ? "正在读取…" : "更多统计" }}
      </Button>
    </section>

    <Dialog v-model:open="detailOpen" title="调用详情">
      <p v-if="detailLoading" role="status">正在读取详情…</p>
      <InlineMessage v-if="detailError" tone="error" announcement="polite">
        {{ detailError }}
      </InlineMessage>
      <template v-else-if="detail">
        <p class="type-body-medium">
          {{ detail.call.supplier }} / {{ detail.call.model }}<br />
          {{ timestamp(detail.call.started_at_ms) }}，{{
            statusLabel(detail.call.status)
          }}<br />
          {{ usageLabel(detail.call.usage) }}<br />
          {{
            costLabel(
              detail.call.estimated_cost,
              detail.call.cost_currency,
              detail.call.cost_status,
            )
          }}
        </p>
        <p class="models-history-id type-body-small color-on-surface-variant">
          {{ detail.call.id }}
        </p>
        <Heading :level="3" variant="title" size="small">请求尝试</Heading>
        <List v-if="detail.attempts.length">
          <ListItem
            v-for="attempt in detail.attempts"
            :key="attempt.id"
            lines="two"
          >
            第 {{ attempt.number }} 次，{{ statusLabel(attempt.status) }}
            <template #supporting-text>
              {{ timestamp(attempt.started_at_ms) }}，耗时
              {{ elapsed(attempt) }}，{{ usageLabel(attempt.usage) }}，{{
                costLabel(
                  attempt.estimated_cost,
                  attempt.cost_currency,
                  attempt.cost_status,
                )
              }}
              <span v-if="attempt.error_code">，{{ attempt.error_code }}</span>
            </template>
            <template v-if="attempt.request_id" #trailing-text>
              {{ attempt.request_id }}
            </template>
          </ListItem>
        </List>
        <p v-else class="type-body-medium">没有供应商请求。</p>
      </template>
      <template #actions>
        <RouterLink
          v-if="returnTo"
          :to="returnTo"
          custom
          v-slot="{ href, navigate }"
        >
          <Button variant="text" :href="href" @click="navigate">
            返回记录
          </Button>
        </RouterLink>
        <Button variant="text" @click="detailOpen = false">关闭</Button>
      </template>
    </Dialog>
  </section>
</template>

<style scoped>
.models-history {
  max-inline-size: 76rem;
  margin-inline: auto;
}

.models-history-filters {
  display: grid;
  grid-template-columns:
    minmax(0, 1.4fr) repeat(2, minmax(10rem, 1fr))
    auto;
  align-items: start;
  gap: var(--md-sys-spacing-16);
}

.models-history-submit {
  align-self: start;
  margin-block-start: var(--md-sys-spacing-8);
}

.models-history-section {
  min-inline-size: 0;
}

.models-history-time {
  white-space: nowrap;
}

.models-history-id {
  overflow-wrap: anywhere;
}

@media (max-width: 839.98px) {
  .models-history-filters {
    grid-template-columns: minmax(0, 1fr);
  }
  .models-history-submit {
    margin-block-start: 0;
  }
  .models-history-submit :deep(button) {
    inline-size: 100%;
  }
  .models-history-section :deep(.yam3x-data-table__table) {
    min-inline-size: 48rem;
  }
}
</style>
