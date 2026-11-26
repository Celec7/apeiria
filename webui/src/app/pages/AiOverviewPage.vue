<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from "vue";
import { RouterLink } from "vue-router";
import { Button } from "@/components/yam3x/button";
import { Card } from "@/components/yam3x/card";
import { Chip } from "@/components/yam3x/chips";
import { Descriptions } from "@/components/yam3x/descriptions";
import { EmptyState } from "@/components/yam3x/empty-state";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction } from "@/components/yam3x/list";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import ShortcutGrid from "@/shared/components/ShortcutGrid.vue";
import { useApplication } from "@/shared/application";
import { formatRelativeTime } from "@/shared/lib/format";
import { useRestart } from "@/shared/restart";
import { createAgentObservationsApi } from "@/features/agent/observations-api";
import { createAgentSettingsApi } from "@/features/agent/settings-api";
import { outcomeLabel, triggerLabel } from "@/features/agent/record-format";
import type {
  AgentSettingsView,
  RunObservation,
} from "@/features/agent/types";
import { createModelsHistoryApi } from "@/features/models/historyApi";
import type { DailyRecord } from "@/features/models/history";

const app = useApplication();
const restart = useRestart();
const agentApi = createAgentSettingsApi(app);
const observationsApi = createAgentObservationsApi(app);
const historyApi = createModelsHistoryApi(app);
const agent = ref<AgentSettingsView>();
const runs = ref<RunObservation[]>();
const daily = ref<DailyRecord[]>();
const dailyTotal = ref(0);
const loading = ref(false);
const agentError = ref("");
const runsError = ref("");
const usageError = ref("");
const lifetime = new AbortController();
const numberFormat = new Intl.NumberFormat("zh-CN");
const amountFormat = new Intl.NumberFormat("zh-CN", {
  maximumFractionDigits: 4,
});
const quickLinks = [
  {
    title: "回复设置",
    supporting: "人格与回复内容",
    route: "/ai/settings/reply",
    icon: "forum",
  },
  {
    title: "模型",
    supporting: "供应商与模型",
    route: "/ai/models",
    icon: "smart_toy",
  },
  {
    title: "执行记录",
    supporting: "查看最近运行",
    route: "/ai/records",
    icon: "history",
  },
  {
    title: "用量与费用",
    supporting: "调用与费用",
    route: "/ai/usage",
    icon: "fact_check",
  },
] as const;

const availableModels = computed(
  () => agent.value?.models.filter((model) => model.available).length ?? 0,
);
const currentModel = computed(() => {
  const model = agent.value?.settings.model;
  if (!model) return undefined;
  return {
    supplier: model.supplier,
    model: model.model,
    available:
      agent.value?.models.some(
        (choice) =>
          choice.value === JSON.stringify([model.supplier, model.model]) &&
          choice.available,
      ) ?? false,
  };
});
const modelsReady = computed(
  () => !!agent.value?.models_enabled && availableModels.value > 0,
);
const replyModelAvailable = computed(() =>
  Boolean(currentModel.value?.available),
);
const agentReady = computed(
  () =>
    modelsReady.value &&
    !!agent.value?.settings.enabled &&
    replyModelAvailable.value &&
    agent.value.applied === true,
);
const readiness = computed(() =>
  agentError.value
    ? "AI 状态未知"
    : loading.value && !agent.value
      ? "读取中"
      : agentReady.value
        ? "AI 已就绪"
        : "AI 待配置",
);
const primaryLabel = computed(() =>
  agentReady.value ? "模型设置" : "配置模型",
);
const statusItems = computed(() => {
  const value = agent.value;
  return [
    {
      key: "service",
      label: "模型服务",
      value: value
        ? value.models_enabled
          ? "已启用"
          : "未启用"
        : "未读取",
    },
    {
      key: "reply",
      label: "回复",
      value: value
        ? value.settings.enabled
          ? "已启用"
          : "已关闭"
        : "未读取",
    },
    {
      key: "models",
      label: "可用模型",
      value: value ? `${availableModels.value} 个` : "未读取",
    },
  ];
});
const pendingItems = computed(() => {
  const value = agent.value;
  if (!value) return [];
  if (!modelsReady.value)
    return [
      {
        key: "models",
        title: value.models_enabled ? "暂无可用模型" : "模型服务未启用",
        route: "/ai/models",
        trailing: "待配置",
      },
    ];
  if (!value.settings.enabled)
    return [
      {
        key: "reply",
        title: "AI 回复已关闭",
        route: "/ai/settings/reply",
        trailing: "待配置",
      },
    ];
  if (!replyModelAvailable.value)
    return [
      {
        key: "model",
        title: "暂无回复模型",
        route: "/ai/settings/reply",
        trailing: "待配置",
      },
    ];
  return [];
});
const restartNeeded = computed(() => agent.value?.applied === false);
const recentRuns = computed(() =>
  [...(runs.value ?? [])]
    .sort((left, right) => right.ended_at_ms - left.ended_at_ms)
    .slice(0, 3),
);
const modelItems = computed(() => {
  const value = currentModel.value;
  if (!value)
    return [
      { key: "supplier", label: "供应商", value: "未配置" },
      { key: "model", label: "模型", value: "未配置" },
      { key: "state", label: "状态", value: "未配置" },
    ];
  return [
    { key: "supplier", label: "供应商", value: value.supplier },
    { key: "model", label: "模型", value: value.model },
    {
      key: "state",
      label: "状态",
      value: value.available ? "可用" : "不可用",
    },
  ];
});
const usage = computed(() => {
  const records = (daily.value ?? []).filter(
    (record) => record.level === "call",
  );
  const calls = records.reduce((sum, record) => sum + record.count, 0);
  const costs = new Map<string, number>();
  let partial = false;
  for (const record of records) {
    for (const [currency, value] of Object.entries(record.cost)) {
      if (value.partial || value.unknown) partial = true;
      costs.set(currency, (costs.get(currency) ?? 0) + Number(value.amount));
    }
  }
  let cost = "未记录";
  if (costs.size === 1) {
    const [currency, amount] = costs.entries().next().value!;
    cost = `${currency} ${amountFormat.format(amount)}`;
  } else if (costs.size > 1) cost = "多币种";
  if (partial && costs.size) cost = `${cost}（部分估算）`;
  return {
    calls,
    cost,
    truncated: dailyTotal.value > (daily.value?.length ?? 0),
  };
});
const usageItems = computed(() => {
  if (usageError.value)
    return [
      { key: "calls", label: "调用（UTC）", value: "未读取" },
      { key: "cost", label: "费用", value: "未读取" },
    ];
  if (!daily.value)
    return [
      { key: "calls", label: "调用（UTC）", value: "读取中" },
      { key: "cost", label: "费用", value: "读取中" },
    ];
  return [
    {
      key: "calls",
      label: "调用（UTC）",
      value: `${usage.value.truncated ? "≥" : ""}${numberFormat.format(usage.value.calls)} 次`,
    },
    { key: "cost", label: "费用", value: usage.value.cost },
  ];
});

function message(value: unknown, fallback: string): string {
  return value instanceof Error && value.message ? value.message : fallback;
}

async function refresh() {
  if (loading.value) return;
  loading.value = true;
  agentError.value = "";
  runsError.value = "";
  usageError.value = "";
  const today = new Date().toISOString().slice(0, 10);
  const [agentResult, runsResult, usageResult] = await Promise.allSettled([
    agentApi.read(lifetime.signal),
    observationsApi.readRuns(undefined, lifetime.signal),
    historyApi.readDaily(
      { startDay: today, endDay: today, limit: 500, offset: 0 },
      lifetime.signal,
    ),
  ]);
  if (lifetime.signal.aborted) return;
  if (agentResult.status === "fulfilled") agent.value = agentResult.value;
  else agentError.value = message(agentResult.reason, "AI 设置无法读取");
  if (runsResult.status === "fulfilled") runs.value = runsResult.value;
  else runsError.value = message(runsResult.reason, "执行记录无法读取");
  if (usageResult.status === "fulfilled") {
    daily.value = usageResult.value.items;
    dailyTotal.value = usageResult.value.total;
  } else usageError.value = message(usageResult.reason, "用量无法读取");
  loading.value = false;
}

onMounted(refresh);
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <div class="ai-overview content-flow">
    <div class="section-toolbar">
      <div class="filter-row">
        <Chip>{{ readiness }}</Chip>
      </div>
      <div class="filter-row">
        <Button variant="outlined" :disabled="loading" @click="refresh">
          <template #icon><Icon name="restart_alt" /></template>
          刷新
        </Button>
        <RouterLink
          to="/ai/models"
          custom
          v-slot="{ href, navigate }"
        >
          <Button :href="href" @click="navigate">{{ primaryLabel }}</Button>
        </RouterLink>
      </div>
    </div>

    <InlineMessage v-if="agentError" tone="error" announcement="polite">
      {{ agentError }}
      <template #actions>
        <Button variant="text" :disabled="loading" @click="refresh">重试</Button>
      </template>
    </InlineMessage>

    <Card v-if="agent" variant="filled">
      <template #content>
        <div class="content-flow-small">
          <Heading :level="2" variant="title" size="medium"
            >AI 状态</Heading
          >
          <Descriptions
            :columns="3"
            layout="stacked"
            :items="statusItems"
          />
        </div>
      </template>
    </Card>

    <InlineMessage
      v-if="restartNeeded"
      tone="warning"
      announcement="polite"
    >
      AI 设置待重启
      <template #actions>
        <Button variant="text" @click="restart.requestReview">重启</Button>
      </template>
    </InlineMessage>

    <div class="ai-columns">
      <div class="content-flow">
        <section
          v-if="pendingItems.length"
          class="content-flow-small"
          aria-labelledby="ai-pending-heading"
        >
          <Heading
            id="ai-pending-heading"
            :level="2"
            variant="title"
            size="medium"
            >待处理</Heading
          >
          <List>
            <RouterLink
              v-for="item in pendingItems"
              :key="item.key"
              :to="item.route"
              custom
              v-slot="{ href, navigate }"
            >
              <ListAction :href="href" @click="navigate">
                {{ item.title }}
                <template #trailing>
                  <span class="ai-trailing">
                    <Chip>{{ item.trailing }}</Chip>
                    <Icon name="chevron_right" />
                  </span>
                </template>
              </ListAction>
            </RouterLink>
          </List>
        </section>

        <section class="content-flow-small" aria-labelledby="ai-quick-heading">
          <Heading
            id="ai-quick-heading"
            :level="2"
            variant="title"
            size="medium"
            >快捷入口</Heading
          >
          <ShortcutGrid :items="quickLinks" />
        </section>

        <section class="content-flow-small" aria-labelledby="ai-runs-heading">
          <Heading
            id="ai-runs-heading"
            :level="2"
            variant="title"
            size="medium"
            >最近执行</Heading
          >
          <LoadingIndicator
            v-if="loading && runs === undefined"
            aria-label="读取执行记录"
          />
          <InlineMessage
            v-else-if="runsError"
            tone="error"
            announcement="polite"
          >
            {{ runsError }}
            <template #actions>
              <Button variant="text" :disabled="loading" @click="refresh"
                >重试</Button
              >
            </template>
          </InlineMessage>
          <EmptyState
            v-else-if="!recentRuns.length"
            title="暂无执行记录"
            :heading-level="3"
            align="start"
          />
          <List v-else aria-label="最近执行">
            <RouterLink
              v-for="run in recentRuns"
              :key="run.run_id"
              :to="`/ai/records/${encodeURIComponent(run.run_id)}`"
              custom
              v-slot="{ href, navigate }"
            >
              <ListAction :href="href" @click="navigate">
                {{ triggerLabel(run.trigger) }}
                <template #supporting-text>{{
                  formatRelativeTime(run.ended_at_ms)
                }}</template>
                <template #trailing>
                  <span class="ai-trailing">
                    <Chip>{{ outcomeLabel(run.outcome) }}</Chip>
                    <Icon name="chevron_right" />
                  </span>
                </template>
              </ListAction>
            </RouterLink>
          </List>
        </section>
      </div>

      <aside class="content-flow">
        <section class="content-flow-small" aria-labelledby="ai-model-heading">
          <Heading
            id="ai-model-heading"
            :level="2"
            variant="title"
            size="medium"
            >当前模型</Heading
          >
          <Card v-if="agent" variant="outlined">
            <template #content>
              <div class="content-flow-small">
                <Descriptions
                  v-if="currentModel"
                  :columns="1"
                  layout="inline"
                  :items="modelItems"
                />
                <p v-else class="type-body-medium">未配置回复模型</p>
                <RouterLink
                  to="/ai/settings/reply"
                  custom
                  v-slot="{ href, navigate }"
                >
                  <Button variant="text" :href="href" @click="navigate"
                    >{{
                      currentModel ? "选择回复模型" : "选择模型"
                    }}</Button
                  >
                </RouterLink>
              </div>
            </template>
          </Card>
          <p v-else class="type-body-medium color-on-surface-variant">
            未读取 AI 设置
          </p>
        </section>

        <section class="content-flow-small" aria-labelledby="ai-usage-heading">
          <Heading
            id="ai-usage-heading"
            :level="2"
            variant="title"
            size="medium"
            >今日用量</Heading
          >
          <Card variant="outlined">
            <template #content>
              <div class="content-flow-small">
                <Descriptions
                  :columns="1"
                  layout="inline"
                  :items="usageItems"
                />
                <RouterLink
                  to="/ai/usage"
                  custom
                  v-slot="{ href, navigate }"
                >
                  <Button variant="text" :href="href" @click="navigate"
                    >用量详情</Button
                  >
                </RouterLink>
              </div>
            </template>
          </Card>
          <InlineMessage
            v-if="usageError"
            tone="warning"
            announcement="polite"
          >
            用量暂不可读取
          </InlineMessage>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.ai-overview {
  max-inline-size: 72rem;
}
.ai-columns {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(16rem, 1fr);
  gap: var(--md-sys-spacing-32);
  align-items: start;
}
.ai-trailing {
  display: inline-flex;
  align-items: center;
  gap: var(--md-sys-spacing-4);
}
@media (max-width: 1199.98px) {
  .ai-columns {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
