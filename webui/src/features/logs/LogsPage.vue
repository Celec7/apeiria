<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from "vue";
import AutocompleteField from "@/shared/components/AutocompleteField.vue";
import { DatePicker } from "@/components/yam3x/date-picker";
import { FormField } from "@/components/yam3x/form-field";
import { Select } from "@/components/yam3x/select";
import { Option } from "@/components/yam3x/option";
import { Button } from "@/components/yam3x/button";
import { useWindowLayout } from "@/shared/layout";
import { DataTable, type DataTableColumn } from "@/components/yam3x/data-table";
import { Chip } from "@/components/yam3x/chips";
import { EmptyState } from "@/components/yam3x/empty-state";
import { ExpandableListItem, List } from "@/components/yam3x/list";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { useApplication } from "@/shared/application";
import { formatTime } from "@/shared/lib/format";
import {
  createLogsApi,
  type LogEntry,
  type LogFilter,
  type LogPage,
} from "@/features/logs/api";
const { desktop } = useWindowLayout();
const columns: DataTableColumn<LogEntry>[] = [
  {
    id: "time",
    label: "时间",
    width: "7rem",
    value: (entry) => formatTime(entry.timestamp * 1000),
  },
  { id: "level", label: "级别", width: "7rem", value: (entry) => entry.level },
  {
    id: "source",
    label: "来源",
    width: "11rem",
    value: (entry) => entry.source,
  },
  { id: "message", label: "内容", value: (entry) => entry.text },
];
const app = useApplication();
const logsApi = createLogsApi(app);
const query = ref("");
const level = ref("0");
const source = ref("");
const sourceNames = ref(new Set<string>());
const sourceOptions = computed(() =>
  Array.from(sourceNames.value, (name) => ({
    value: name,
    label: name,
  })).reverse(),
);
const period = ref("24h");
const fromDate = ref<string | null>(null);
const throughDate = ref<string | null>(null);
const periodLabels: Record<string, string> = {
  "24h": "过去 24 小时",
  "7d": "过去 7 天",
  "30d": "过去 30 天",
  custom: "自定义日期",
  all: "全部保留记录",
};
const filtersSummary = computed(() => {
  const parts = [];
  if (source.value.trim()) parts.push(`来源 ${source.value.trim()}`);
  parts.push(periodLabels[period.value] ?? period.value);
  return parts.join("，");
});
const filtersOpen = ref(false);
const entries = ref<LogEntry[]>([]);
const busy = ref(false);
const error = ref("");
const gap = ref("");
const connection = ref("尚未读取");
const paused = ref(false);
const more = ref(false);
let older: string | null = null;
interface HistoryPage {
  entries: LogEntry[];
  older: string | null;
  more: boolean;
  gap: string;
}
const newerPages = ref<HistoryPage[]>([]);
const tail = ref<string | null>(null);
const viewingOlder = ref(false);
const streamFailed = ref(false);
let applied: LogFilter = { query: "", level: "0", source: "" };
let controller = new AbortController();
let stream: EventSource | undefined;
let generation = 0;
let alive = true;
function stop() {
  stream?.close();
  stream = undefined;
}
function rememberSource(name: string) {
  if (!name.trim() || name.length > 256 || sourceNames.value.has(name)) return;
  const names = sourceNames.value;
  names.add(name);
  if (names.size > 100) names.delete(names.values().next().value!);
}
function selectedFilter(): LogFilter | undefined {
  const filter: LogFilter = {
    query: query.value,
    level: level.value,
    source: source.value.trim(),
  };
  if (period.value === "all") return filter;
  if (period.value === "custom") {
    if (!fromDate.value || !throughDate.value) {
      error.value = "请选择完整的起止日期。";
      return;
    }
    const start = new Date(`${fromDate.value}T00:00:00`);
    const end = new Date(`${throughDate.value}T00:00:00`);
    end.setDate(end.getDate() + 1);
    if (
      !Number.isFinite(start.getTime()) ||
      !Number.isFinite(end.getTime()) ||
      end <= start
    ) {
      error.value = "结束日期不能早于开始日期。";
      return;
    }
    filter.start = String(start.getTime() / 1000);
    filter.end = String(end.getTime() / 1000);
    return filter;
  }
  const hours = period.value === "24h" ? 24 : period.value === "7d" ? 168 : 720;
  filter.start = String(Date.now() / 1000 - hours * 60 * 60);
  return filter;
}
function follow() {
  stop();
  if (!alive || paused.value || !tail.value) return;
  const current = generation;
  const source = new EventSource(logsApi.streamUrl(applied, tail.value));
  stream = source;
  connection.value = "连接中";
  const active = () => alive && current === generation && stream === source;
  source.onopen = () => {
    if (active()) connection.value = "实时跟随";
  };
  source.addEventListener("log", (event) => {
    if (!active()) return;
    const entry = JSON.parse((event as MessageEvent).data) as LogEntry;
    rememberSource(entry.source);
    tail.value = entry.cursor;
    if (!entries.value.some((item) => item.cursor === entry.cursor)) {
      entries.value = [...entries.value, entry].slice(-500);
      if (entries.value.length === 500) {
        older = null;
        more.value = true;
      }
    }
  });
  source.addEventListener("cursor", (event) => {
    if (active())
      tail.value = (event as MessageEvent).lastEventId || tail.value;
  });
  source.addEventListener("gap", (event) => {
    if (active()) gap.value = JSON.parse((event as MessageEvent).data).detail;
  });
  source.addEventListener("session", () => {
    if (active()) {
      stop();
      app.expire();
    }
  });
  source.onerror = async (event) => {
    if (!active()) return;
    if (event instanceof MessageEvent && typeof event.data === "string") {
      stop();
      streamFailed.value = true;
      connection.value = "补读已停止";
      try {
        error.value =
          JSON.parse(event.data).detail || "日志暂不可用，请重新读取历史";
      } catch {
        error.value = "日志流返回了无法读取的记录，请重新读取历史";
      }
      return;
    }
    connection.value = "正在重新连接并补读";
    try {
      await app.confirmSession(controller.signal);
    } catch {
      /* Authentication expiry is owned by the app; an offline read keeps its state. */
    }
    if (active() && source.readyState === 2) {
      stop();
      streamFailed.value = true;
      connection.value = "补读已停止";
      error.value = "无法继续补读日志，请重新读取历史。";
    }
  };
}
async function read(mode: "filter" | "older" | "latest" = "filter") {
  if (busy.value) return;
  const filter = mode === "filter" ? selectedFilter() : applied;
  if (!filter) return;
  stop();
  controller.abort();
  controller = new AbortController();
  const current = ++generation;
  busy.value = true;
  error.value = "";
  const before =
    mode === "older" ? (older ?? entries.value[0]?.cursor) : undefined;
  try {
    const page: LogPage = await logsApi.readPage(
      filter,
      before || undefined,
      controller.signal,
    );
    if (!alive || current !== generation) return;
    for (const entry of page.entries) rememberSource(entry.source);
    if (mode === "older") {
      const seen = new Set(entries.value.map((item) => item.cursor));
      newerPages.value = [
        ...newerPages.value,
        { entries: entries.value, older, more: more.value, gap: gap.value },
      ].slice(-10);
      entries.value = page.entries.filter((item) => !seen.has(item.cursor));
      paused.value = true;
      viewingOlder.value = true;
    } else {
      entries.value = page.entries;
      newerPages.value = [];
      applied = filter;
      tail.value = page.tail;
      if (mode === "latest") paused.value = false;
      viewingOlder.value = false;
      streamFailed.value = false;
    }
    older = page.cursor;
    more.value = page.more;
    gap.value =
      page.error ||
      (page.gap
        ? "部分日志已轮转或不可读取，记录可能不完整。"
        : page.failed_writes
          ? "日志采集曾写入失败，部分输出未保留。"
          : "");
    connection.value = paused.value ? "已暂停" : "连接中";
    follow();
  } catch (failure) {
    if (alive && current === generation && !controller.signal.aborted) {
      error.value = failure instanceof Error ? failure.message : "日志读取失败";
      if (!paused.value && tail.value) follow();
    }
  } finally {
    if (alive && current === generation) busy.value = false;
  }
}
function newer() {
  const page = newerPages.value.at(-1);
  if (!page) return;
  newerPages.value = newerPages.value.slice(0, -1);
  entries.value = page.entries;
  older = page.older;
  more.value = page.more;
  gap.value = page.gap;
  viewingOlder.value = true;
}
function toggle() {
  if (viewingOlder.value || streamFailed.value) {
    void read("latest");
    return;
  }
  paused.value = !paused.value;
  if (paused.value) {
    stop();
    connection.value = "已暂停";
  } else follow();
}
onMounted(() => read());
onScopeDispose(() => {
  alive = false;
  generation++;
  controller.abort();
  stop();
});
</script>
<template>
  <section class="content-flow" aria-label="应用日志">
    <form class="content-flow" @submit.prevent="read()">
      <div class="log-filters log-primary-filters">
        <FormField float-label="always" label="日志级别" width="100%"
          ><Select v-model="level" :disabled="busy"
            ><Option value="0" label="全部" /><Option
              value="20"
              label="INFO 及以上" /><Option
              value="30"
              label="WARNING 及以上" /><Option
              value="40"
              label="ERROR 及以上" /></Select
        ></FormField>
        <FormField float-label="always" label="搜索日志" width="100%"
          ><input
            v-model="query"
            name="log-query"
            autocomplete="off"
            spellcheck="false"
            maxlength="256"
            :disabled="busy"
        /></FormField>
        <div class="log-filter-submit">
          <Button type="submit" :disabled="busy">{{
            busy ? "读取中" : "筛选"
          }}</Button>
        </div>
      </div>

      <List aria-label="更多日志筛选">
        <ExpandableListItem v-model:open="filtersOpen">
          更多筛选
          <template #supporting-text>{{ filtersSummary }}</template>
          <template #items>
            <div role="listitem" class="log-filters log-more-filters">
              <AutocompleteField
                v-model="source"
                :options="sourceOptions"
                label="来源包含"
                name="log-source"
                :maxlength="256"
                :disabled="busy"
              />
              <FormField float-label="always" label="时间范围" width="100%"
                ><Select v-model="period" :disabled="busy"
                  ><Option value="24h" label="过去 24 小时" /><Option
                    value="7d"
                    label="过去 7 天" /><Option
                    value="30d"
                    label="过去 30 天" /><Option
                    value="custom"
                    label="自定义" /><Option
                    value="all"
                    label="全部保留记录" /></Select
              ></FormField>
              <template v-if="period === 'custom'">
                <fieldset class="date-filter" :disabled="busy" :inert="busy">
                  <DatePicker
                    v-model="fromDate"
                    label="开始日期"
                    locale="zh-CN"
                    mode="modal"
                    clearable
                  />
                </fieldset>
                <fieldset class="date-filter" :disabled="busy" :inert="busy">
                  <DatePicker
                    v-model="throughDate"
                    label="结束日期"
                    locale="zh-CN"
                    mode="modal"
                    clearable
                  />
                </fieldset>
              </template>
            </div>
          </template>
        </ExpandableListItem>
      </List>
    </form>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <InlineMessage v-if="gap" tone="warning" announcement="polite">{{
      gap
    }}</InlineMessage>
    <div class="section-toolbar">
      <div class="filter-row">
        <Chip v-if="connection" role="status">{{ connection }}</Chip>
        <Button
          v-if="tail || streamFailed"
          variant="text"
          :disabled="busy"
          @click="toggle"
          >{{
            streamFailed
              ? "重新读取"
              : viewingOlder
                ? "返回最新"
                : paused
                  ? "继续跟随"
                  : "暂停跟随"
          }}</Button
        >
      </div>
      <div class="filter-row">
        <Button
          v-if="more"
          variant="text"
          :disabled="busy"
          @click="read('older')"
          >更早记录</Button
        >
        <Button
          v-if="newerPages.length"
          variant="text"
          :disabled="busy"
          @click="newer"
          >较新记录</Button
        >
      </div>
    </div>
    <DataTable
      v-if="desktop && entries.length"
      caption="日志记录"
      :columns="columns"
      :rows="entries"
      :row-key="(entry) => entry.cursor"
    >
      <template #cell-time="{ row, value }">
        <time :datetime="new Date(row.timestamp * 1000).toISOString()">{{
          value
        }}</time>
      </template>
      <template #cell-level="{ value }"
        ><Chip>{{ value }}</Chip></template
      >
      <template #cell-message="{ row }">
        <pre class="log-text">{{ row.text }}</pre>
        <Chip v-if="row.truncated">内容截断</Chip>
      </template>
    </DataTable>
    <ol v-else-if="entries.length" class="log-records" aria-label="日志记录">
      <li v-for="entry in entries" :key="entry.cursor" class="log-record">
        <div class="log-label">
          <time :datetime="new Date(entry.timestamp * 1000).toISOString()">{{
            formatTime(entry.timestamp * 1000)
          }}</time>
          <Chip>{{ entry.level }}</Chip>
          <span>{{ entry.source }}</span>
        </div>
        <pre class="log-text">{{ entry.text }}</pre>
        <Chip v-if="entry.truncated">内容截断</Chip>
      </li>
    </ol>
    <LoadingIndicator v-else-if="busy" aria-label="读取日志" />
    <EmptyState
      v-else-if="!error"
      :title="more ? '本页无匹配' : '无匹配日志'"
      :heading-level="2"
      align="start"
    />
  </section>
</template>

<style scoped>
.log-filters {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));
  gap: var(--md-sys-spacing-16);
  align-items: start;
}
.log-more-filters {
  padding: var(--md-sys-spacing-8) var(--md-sys-spacing-16)
    var(--md-sys-spacing-16);
}
.log-filter-submit {
  align-self: start;
  margin-block-start: var(--md-sys-spacing-8);
}
.log-primary-filters {
  grid-template-columns: minmax(0, 16rem) minmax(0, 1fr) auto;
  align-items: start;
}
@media (max-width: 599.98px) {
  .log-primary-filters {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
