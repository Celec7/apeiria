<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";
import CollectionPane from "@/shared/components/CollectionPane.vue";
import { Chip } from "@/components/yam3x/chips";
import { EmptyState } from "@/components/yam3x/empty-state";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import { useApplication } from "@/shared/application";
import { createAgentObservationsApi } from "@/features/agent/observations-api";
import { Button } from "@/components/yam3x/button";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction } from "@/components/yam3x/list";
import RunDetail from "@/features/agent/RunDetail.vue";
import {
  outcomeLabel,
  timestamp,
  triggerLabel,
} from "@/features/agent/record-format";
import type {
  RunInspection,
  RunObservation,
  RunTraceEvent,
} from "@/features/agent/types";

const app = useApplication();
const observationsApi = createAgentObservationsApi(app);
const route = useRoute();
const runs = ref<RunObservation[]>([]);
const inspection = ref<RunInspection>();
const timeline = ref<RunTraceEvent[]>([]);
const runLoading = ref(false);
const detailLoading = ref(false);
const timelineLoading = ref(false);
const runError = ref("");
const detailError = ref("");
const nextAfter = ref<number | null>(null);
let runRead: AbortController | undefined;
let detailRead: AbortController | undefined;
let runGeneration = 0;
let detailGeneration = 0;

function setRuns(value: RunObservation[]): void {
  runs.value = value;
}

const selectedRunId = computed(() => String(route.params.run || ""));
const selectedRun = computed(
  () =>
    inspection.value?.summary ??
    runs.value.find((run) => run.run_id === selectedRunId.value),
);
async function readRuns(append = false): Promise<void> {
  if (runLoading.value) return;
  runRead?.abort();
  const controller = new AbortController();
  runRead = controller;
  const current = ++runGeneration;
  runLoading.value = true;
  runError.value = "";
  try {
    const last = append ? runs.value.at(-1) : undefined;
    const before = last
      ? ([last.retention_at_ms, last.run_id] as const)
      : undefined;
    const page = await observationsApi.readRuns(before, controller.signal);
    if (controller.signal.aborted || current !== runGeneration) return;
    setRuns(append ? [...runs.value, ...page] : page);
  } catch {
    if (!controller.signal.aborted && current === runGeneration)
      runError.value = "执行记录无法读取。请重新读取。";
  } finally {
    if (!controller.signal.aborted && current === runGeneration)
      runLoading.value = false;
  }
}

async function readTimeline(append = false): Promise<void> {
  const runId = selectedRunId.value;
  if (!runId || detailLoading.value || timelineLoading.value) return;
  const current = detailGeneration;
  const after = append ? nextAfter.value : null;
  if (append && after === null) return;
  const controller = new AbortController();
  detailRead = controller;
  if (append) timelineLoading.value = true;
  else detailLoading.value = true;
  detailError.value = "";
  try {
    const value = await observationsApi.readInspection(
      runId,
      after,
      controller.signal,
    );
    if (
      controller.signal.aborted ||
      current !== detailGeneration ||
      runId !== selectedRunId.value
    )
      return;
    if (value.summary.run_id !== runId) {
      detailError.value = "返回的执行记录与当前选择不一致。";
      return;
    }
    inspection.value = value;
    timeline.value = append
      ? [...timeline.value, ...value.timeline.items]
      : value.timeline.items;
    nextAfter.value = value.timeline.next_after;
    if (!runs.value.some((run) => run.run_id === runId))
      setRuns([value.summary, ...runs.value]);
  } catch {
    if (!controller.signal.aborted && current === detailGeneration)
      detailError.value = "执行过程无法读取。摘要可能已过期，请重新选择记录。";
  } finally {
    if (!controller.signal.aborted && current === detailGeneration) {
      detailLoading.value = false;
      timelineLoading.value = false;
    }
  }
}

const returnTo = computed(() =>
  selectedRunId.value ? route.fullPath : "/ai/records",
);

watch(
  selectedRunId,
  () => {
    detailRead?.abort();
    detailGeneration++;
    inspection.value = undefined;
    timeline.value = [];
    nextAfter.value = null;
    detailError.value = "";
    detailLoading.value = false;
    timelineLoading.value = false;
    if (selectedRunId.value) void readTimeline();
  },
  { immediate: true },
);

onMounted(() => {
  if (!runs.value.length) void readRuns();
});
onScopeDispose(() => {
  runGeneration++;
  detailGeneration++;
  runRead?.abort();
  detailRead?.abort();
});
</script>

<template>
  <CollectionPane :selected="!!selectedRunId" label="执行记录宽度">
    <template #header>
      <div class="ai-records-toolbar">
        <div class="section-toolbar">
          <Heading :level="2" variant="title" size="medium"
            >最近记录</Heading
          >
          <div class="filter-row">
            <span
              v-if="runs.length"
              class="type-body-small color-on-surface-variant"
              >已加载 {{ runs.length }} 条</span
            >
            <Button variant="text" :disabled="runLoading" @click="readRuns()"
              >刷新</Button
            >
          </div>
        </div>
        <InlineMessage v-if="runError" tone="error" announcement="polite">{{
          runError
        }}</InlineMessage>
      </div>
    </template>
    <template #directory>
      <LoadingIndicator
        v-if="runLoading && !runs.length"
        aria-label="读取执行记录"
      />
      <EmptyState
        v-else-if="!runs.length && !runError"
        title="暂无执行记录"
        :heading-level="2"
        align="start"
      />
      <List v-if="runs.length" aria-label="执行记录列表">
        <RouterLink
          v-for="run in runs"
          :key="run.run_id"
          :to="`/ai/records/${encodeURIComponent(run.run_id)}`"
          custom
          v-slot="{ href, navigate }"
        >
          <ListAction
            :href="href"
            :aria-current="selectedRunId === run.run_id ? 'page' : undefined"
            @click="navigate"
          >
            {{ triggerLabel(run.trigger) }}
            <template #supporting-text>{{
              timestamp(run.ended_at_ms)
            }}</template>
            <template #trailing
              ><Chip>{{ outcomeLabel(run.outcome) }}</Chip></template
            >
          </ListAction>
        </RouterLink>
      </List>
      <Button
        v-if="runs.length && runs.length % 50 === 0"
        variant="text"
        :disabled="runLoading"
        @click="readRuns(true)"
        >更早记录</Button
      >
    </template>
    <template #detail="{ dual }">
      <RouterLink
        v-if="selectedRunId && !dual"
        to="/ai/records"
        custom
        v-slot="{ href, navigate }"
      >
        <Button
          variant="text"
          :href="href"
          aria-label="返回执行记录"
          @click="navigate"
          >返回</Button
        >
      </RouterLink>
      <RunDetail
        :run-id="selectedRunId"
        :run="selectedRun"
        :timeline="timeline"
        :loading="detailLoading"
        :timeline-loading="timelineLoading"
        :error="detailError"
        :next-after="nextAfter"
        :return-to="returnTo"
        @load-more="readTimeline(true)"
      />
    </template>
  </CollectionPane>
</template>

<style scoped>
.ai-records-toolbar {
  display: grid;
  justify-items: start;
  gap: var(--md-sys-spacing-8);
}
</style>
