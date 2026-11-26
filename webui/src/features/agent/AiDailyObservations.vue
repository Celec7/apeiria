<script setup lang="ts">
import { onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { createAgentObservationsApi } from "@/features/agent/observations-api";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { ExpandableListItem, List, ListItem } from "@/components/yam3x/list";
import type { DailyObservation } from "@/features/agent/types";

const props = defineProps<{ start: string | null; end: string | null }>();
const app = useApplication();
const observationsApi = createAgentObservationsApi(app);
const rows = ref<DailyObservation[]>([]);
const loading = ref(false);
const error = ref(false);
const open = ref(false);
const controller = new AbortController();

async function read(): Promise<void> {
  if (loading.value) return;
  loading.value = true;
  error.value = false;
  try {
    const value = await observationsApi.readDaily(
      props.start,
      props.end,
      controller.signal,
    );
    if (!controller.signal.aborted) rows.value = value;
  } catch {
    if (!controller.signal.aborted) error.value = true;
  } finally {
    if (!controller.signal.aborted) loading.value = false;
  }
}

function dimensionLabel(value: DailyObservation["dimension"]): string {
  return { run: "执行", model: "模型", tool: "工具", delivery: "发送" }[value];
}

function triggerLabel(value: DailyObservation["trigger"]): string {
  return {
    message: "消息",
    interaction: "互动",
    scheduled: "定时任务",
    mixed: "多种触发",
  }[value];
}

function modeLabel(value: DailyObservation["mode"]): string {
  return value === "session" ? "会话式" : "启发式";
}

function resultLabel(value: string): string {
  return (
    {
      finished: "完成",
      silent: "未发送回复",
      failed: "失败",
      interrupted: "中断",
      cancelled: "已取消",
      success: "成功",
      not_executed: "未执行",
      partial: "部分完成",
      unknown: "结果未确认",
      sent: "已发送",
    }[value] ?? value
  );
}

watch(
  () => [props.start, props.end] as const,
  () => void read(),
  { immediate: true },
);
onScopeDispose(() => controller.abort());
</script>

<template>
  <section class="ai-daily-observations content-flow-small">
    <List aria-label="AI 日汇总">
      <ExpandableListItem v-model:open="open">
        AI 日汇总
        <template #supporting-text>
          {{ rows.length ? `${rows.length} 组` : "执行、模型、工具与发送" }}
        </template>
        <template #items>
          <ListItem
            v-for="(row, index) in rows"
            :key="`${row.day}-${row.dimension}-${row.value}-${row.result}-${index}`"
            lines="three"
          >
            {{ row.dimension === "run" ? "全部执行" : row.value }}
            <template #overline>
              {{ row.day }}，{{ dimensionLabel(row.dimension) }}
            </template>
            <template #supporting-text>
              {{ modeLabel(row.mode) }}，{{ triggerLabel(row.trigger) }}，{{
                resultLabel(row.result)
              }}，{{ row.duration_ms.toLocaleString("zh-CN") }} ms
            </template>
            <template #trailing-text>
              {{ row.count.toLocaleString("zh-CN") }} 次
            </template>
          </ListItem>
        </template>
      </ExpandableListItem>
    </List>
    <InlineMessage v-if="open && error" tone="error" announcement="polite">
      日期范围无效或日汇总无法读取，请调整范围后重试。
    </InlineMessage>
    <p v-if="open && loading && !rows.length" role="status">
      正在读取日汇总…
    </p>
    <p
      v-else-if="open && !rows.length && !error"
      class="type-body-medium color-on-surface-variant"
    >
      当前范围内没有 AI 日汇总。
    </p>
  </section>
</template>

<style scoped>
.ai-daily-observations {
  min-inline-size: 0;
}
</style>
