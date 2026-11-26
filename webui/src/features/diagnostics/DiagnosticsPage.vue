<script setup lang="ts">
import { computed, onScopeDispose, ref } from "vue";
import { Button } from "@/components/yam3x/button";
import { Card } from "@/components/yam3x/card";
import { Chip } from "@/components/yam3x/chips";
import { EmptyState } from "@/components/yam3x/empty-state";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import {
  ExpandableListItem,
  List,
  ListItem,
} from "@/components/yam3x/list";
import { LinearProgressIndicator } from "@/components/yam3x/progress-indicator";
import { useApplication } from "@/shared/application";
import { formatDateTime } from "@/shared/lib/format";
import {
  createDiagnosticsApi,
  type DiagnosticCheck,
  type DiagnosticReport,
} from "@/features/diagnostics/api";

const app = useApplication();
const diagnosticsApi = createDiagnosticsApi(app);
const report = ref<DiagnosticReport>();
const busy = ref(false);
const error = ref("");
const passedOpen = ref(false);
const lifetime = new AbortController();
const names: Record<string, string> = {
  configuration: "配置",
  credentials: "管理员凭据",
  database: "数据库",
  extensions: "扩展环境",
  frontend: "前端发布",
  superusers: "超级用户",
};
const states = {
  passed: "通过",
  warning: "提醒",
  failed: "异常",
  blocked: "未检查",
};
const order: Record<DiagnosticCheck["status"], number> = {
  failed: 0,
  warning: 1,
  blocked: 2,
  passed: 3,
};
const sortedChecks = computed(() =>
  [...(report.value?.checks ?? [])].sort(
    (left, right) => order[left.status] - order[right.status],
  ),
);
const counts = computed(() => ({
  passed: sortedChecks.value.filter((check) => check.status === "passed")
    .length,
  warning: sortedChecks.value.filter((check) => check.status === "warning")
    .length,
  failed: sortedChecks.value.filter((check) => check.status === "failed")
    .length,
  blocked: sortedChecks.value.filter((check) => check.status === "blocked")
    .length,
}));
const attentionChecks = computed(() =>
  sortedChecks.value.filter((check) => check.status !== "passed"),
);
const passedChecks = computed(() =>
  sortedChecks.value.filter((check) => check.status === "passed"),
);
const overall = computed(() =>
  counts.value.failed
    ? "需要处理"
    : counts.value.warning
      ? "需要关注"
      : counts.value.blocked
        ? "部分未检查"
        : "全部通过",
);

async function inspect() {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const value = await diagnosticsApi.inspect(lifetime.signal);
    if (!lifetime.signal.aborted) report.value = value;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "检查未完成";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

onScopeDispose(() => lifetime.abort());
</script>

<template>
  <section class="content-flow diagnostics-report" aria-label="检查结果">
    <InlineMessage v-if="error" tone="error" announcement="polite">
      {{ error }}{{ report ? "，保留上次结果" : "" }}
      <template #actions>
        <Button variant="text" :disabled="busy" @click="inspect">重试</Button>
      </template>
    </InlineMessage>

    <EmptyState
      v-if="!report && !busy && !error"
      title="尚未检查"
      :heading-level="2"
      align="start"
    >
      <template #actions>
        <Button :disabled="busy" @click="inspect">开始检查</Button>
      </template>
    </EmptyState>
    <LinearProgressIndicator
      v-else-if="!report && busy"
      mode="indeterminate"
      aria-label="正在检查"
    />

    <template v-if="report">
      <Card variant="filled">
        <template #content>
          <div class="diagnostics-summary">
            <div class="content-flow-small">
              <Heading :level="2" variant="title" size="medium"
                >检查结果</Heading
              >
              <p class="type-headline-small">{{ overall }}</p>
              <div class="filter-row">
                <Chip>通过 {{ counts.passed }}</Chip>
                <Chip v-if="counts.warning">提醒 {{ counts.warning }}</Chip>
                <Chip v-if="counts.failed">异常 {{ counts.failed }}</Chip>
                <Chip v-if="counts.blocked">未检查 {{ counts.blocked }}</Chip>
              </div>
              <time
                class="type-body-small color-on-surface-variant"
                :datetime="report.checked_at"
                >{{ formatDateTime(report.checked_at) }}</time
              >
            </div>
            <Button :disabled="busy" @click="inspect">{{
              busy ? "检查中…" : "重新检查"
            }}</Button>
          </div>
        </template>
      </Card>

      <LinearProgressIndicator
        v-if="busy"
        mode="indeterminate"
        aria-label="正在重新检查"
      />

      <section
        v-if="attentionChecks.length"
        class="content-flow-small"
        aria-label="需要处理的检查"
      >
        <List
          variant="segmented"
          class="tonal-list"
          aria-label="需要处理的检查项"
        >
          <ListItem v-for="check in attentionChecks" :key="check.name">
            {{ names[check.name] || check.name }}
            <template #supporting-text>{{ check.detail }}</template>
            <template #trailing>
              <Chip>{{ states[check.status] }}</Chip>
            </template>
          </ListItem>
        </List>
      </section>

      <List v-if="passedChecks.length" aria-label="通过的检查项">
        <ExpandableListItem v-model:open="passedOpen">
          通过 {{ passedChecks.length }} 项
          <template #items>
            <div role="listitem" class="diagnostics-passed">
              <div
                v-for="check in passedChecks"
                :key="check.name"
                class="diagnostics-passed-row"
              >
                <div>
                  <div>{{ names[check.name] || check.name }}</div>
                  <div class="type-body-small color-on-surface-variant">
                    {{ check.detail }}
                  </div>
                </div>
                <Chip>{{ states[check.status] }}</Chip>
              </div>
            </div>
          </template>
        </ExpandableListItem>
      </List>
    </template>
  </section>
</template>

<style scoped>
.diagnostics-report {
  max-inline-size: 48rem;
}
.diagnostics-summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-16);
}
.diagnostics-summary time {
  display: block;
}
.diagnostics-passed {
  display: grid;
  gap: var(--md-sys-spacing-12);
  padding: var(--md-sys-spacing-12) var(--md-sys-spacing-16);
}
.diagnostics-passed-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--md-sys-spacing-12);
}

</style>
