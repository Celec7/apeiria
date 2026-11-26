<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from "vue";
import { RouterLink } from "vue-router";
import { Button } from "@/components/yam3x/button";
import { Card } from "@/components/yam3x/card";
import { Chip } from "@/components/yam3x/chips";
import { Descriptions } from "@/components/yam3x/descriptions";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction, ListItem } from "@/components/yam3x/list";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import ShortcutGrid from "@/shared/components/ShortcutGrid.vue";
import { useApplication } from "@/shared/application";
import {
  createMaintenanceApi,
  type MaintenanceOwner,
  type MaintenanceOwnerAttention,
} from "@/features/maintenance/maintenance-api";
import { createAgentSettingsApi } from "@/features/agent/settings-api";
import type { AgentSettingsView } from "@/features/agent/types";

const app = useApplication();
const instance = app.instance;
const maintenanceApi = createMaintenanceApi(app);
const agentApi = createAgentSettingsApi(app);
const busy = ref(false);
const error = ref("");
const attention = ref<MaintenanceOwnerAttention[]>();
const attentionUnavailable = ref(false);
const agent = ref<AgentSettingsView>();
const agentUnavailable = ref(false);
const lifetime = new AbortController();
const ownerLabels: Record<MaintenanceOwner, string> = {
  extensions: "扩展",
};
const ownerRoutes: Record<MaintenanceOwner, string> = {
  extensions: "/extensions/plugins",
};
const quickLinks = [
  {
    title: "日志",
    supporting: "查看运行日志",
    route: "/run/logs",
    icon: "article",
  },
  {
    title: "诊断",
    supporting: "检查应用状态",
    route: "/run/diagnostics",
    icon: "fact_check",
  },
  {
    title: "运行设置",
    supporting: "调整启动与重启",
    route: "/run/settings",
    icon: "settings",
  },
  {
    title: "扩展",
    supporting: "管理插件与适配器",
    route: "/extensions/plugins",
    icon: "extension",
  },
] as const;
const visibleAttention = computed(
  () => attention.value?.filter((item) => item.status !== "clear") ?? [],
);
const connections = computed(() => instance.value?.bot_connections);
const externalConnections = computed(
  () =>
    connections.value?.filter((item) => !/webchat/i.test(item.adapter)) ?? [],
);
const webchatConnections = computed(
  () =>
    connections.value?.filter((item) => /webchat/i.test(item.adapter)) ?? [],
);
const availableModels = computed(
  () => agent.value?.models.filter((item) => item.available) ?? [],
);
const modelsReady = computed(
  () => !!agent.value?.models_enabled && availableModels.value.length > 0,
);
const replyModelAvailable = computed(() => {
  const model = agent.value?.settings.model;
  if (!model) return false;
  return availableModels.value.some(
    (item) => item.value === JSON.stringify([model.supplier, model.model]),
  );
});
const agentReady = computed(
  () =>
    modelsReady.value &&
    !!agent.value?.settings.enabled &&
    replyModelAvailable.value &&
    agent.value.applied === true,
);
const aiLabel = computed(() =>
  agentReady.value
    ? "已就绪"
    : agentUnavailable.value
      ? "未知"
      : busy.value
        ? "读取中"
        : "待配置",
);
const setupSteps = computed(() => {
  const settings = agent.value;
  if (!settings) return [];
  if (!modelsReady.value)
    return [
      {
        title: settings.models_enabled ? "暂无可用模型" : "模型服务未启用",
        route: "/ai/models",
      },
    ];
  if (!agentReady.value)
    return [
      {
        title: !settings.settings.enabled
          ? "AI 回复已关闭"
          : !replyModelAvailable.value
            ? "暂无回复模型"
            : settings.applied === false
              ? "AI 回复待重启"
              : "AI 运行状态未知",
        route: "/ai/settings/reply",
      },
    ];
  return [];
});
const pendingItems = computed(() => [
  ...visibleAttention.value.map((item) => ({
    key: `attention:${item.owner}`,
    title: ownerLabels[item.owner],
    trailing: item.status === "unknown" ? "状态未知" : `${item.count} 项待处理`,
    route: ownerRoutes[item.owner],
  })),
  ...setupSteps.value.map((step, index) => ({
    key: `setup:${index}:${step.route}`,
    title: step.title,
    trailing: "待配置",
    route: step.route,
  })),
]);
const hasPending = computed(
  () => attentionUnavailable.value || pendingItems.value.length > 0,
);
const uptime = computed(() => {
  const minutes = Math.floor((instance.value?.uptime_seconds ?? 0) / 60);
  return minutes < 60
    ? `${minutes} 分钟`
    : `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分钟`;
});
const statusItems = computed(() => [
  { key: "version", label: "版本", value: instance.value?.version ?? "未读取" },
  { key: "uptime", label: "运行时间", value: uptime.value },
  { key: "ai", label: "AI 回复", value: aiLabel.value },
]);
const systemItems = computed(() => {
  const value = instance.value;
  if (!value) return [];
  return [
    {
      key: "database",
      label: "数据库",
      value: value.database === "connected" ? "已连接" : "未知",
    },
    { key: "plugins", label: "已加载插件", value: value.plugins },
    {
      key: "restart",
      label: "重启",
      value: value.restart_required
        ? "待重启"
        : value.restart_required === null
          ? "未知"
          : "无需",
    },
  ];
});

async function refresh() {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  const [status, tasks, settings] = await Promise.allSettled([
    app.refresh(lifetime.signal),
    maintenanceApi.readAttention(lifetime.signal),
    agentApi.read(lifetime.signal),
  ]);
  if (lifetime.signal.aborted) return;
  if (status.status === "rejected")
    error.value =
      status.reason instanceof Error ? status.reason.message : "无法读取状态";
  if (tasks.status === "fulfilled") {
    attention.value = tasks.value;
    attentionUnavailable.value = false;
  } else {
    attention.value = undefined;
    attentionUnavailable.value = true;
  }
  if (settings.status === "fulfilled") {
    agent.value = settings.value;
    agentUnavailable.value = false;
  } else {
    agent.value = undefined;
    agentUnavailable.value = true;
  }
  busy.value = false;
}
onMounted(refresh);
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <div class="run-overview content-flow">
    <div class="section-toolbar">
      <div class="filter-row">
        <Chip v-if="instance">{{ error ? "状态待刷新" : "应用在线" }}</Chip>
        <LoadingIndicator v-else-if="busy" aria-label="读取实例" />
      </div>
      <Button variant="outlined" :disabled="busy" @click="refresh">
        <template #icon><Icon name="restart_alt" /></template>
        刷新
      </Button>
    </div>

    <InlineMessage v-if="error" tone="error" announcement="polite">
      {{ error }}
    </InlineMessage>

    <Card v-if="instance" variant="filled">
      <template #content>
        <div class="content-flow-small">
          <Heading :level="2" variant="title" size="medium"
            >运行状态</Heading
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
      v-if="instance?.restart_required"
      tone="warning"
      announcement="polite"
      >变更待重启</InlineMessage
    >
    <InlineMessage
      v-else-if="instance?.restart_required === null"
      tone="warning"
      announcement="polite"
      >重启状态未知</InlineMessage
    >

    <div v-if="instance" class="overview-columns">
      <div class="content-flow">
        <section
          v-if="hasPending"
          class="content-flow-small"
          aria-labelledby="pending-heading"
        >
          <Heading
            id="pending-heading"
            :level="2"
            variant="title"
            size="medium"
            >待处理</Heading
          >
          <InlineMessage
            v-if="attentionUnavailable"
            tone="error"
            announcement="polite"
          >
            待办读取失败
            <template #actions>
              <Button variant="text" :disabled="busy" @click="refresh"
                >重试</Button
              >
            </template>
          </InlineMessage>
          <List v-if="pendingItems.length">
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
                  <span class="overview-trailing">
                    <Chip>{{ item.trailing }}</Chip>
                    <Icon name="chevron_right" />
                  </span>
                </template>
              </ListAction>
            </RouterLink>
          </List>
        </section>

        <section class="content-flow-small" aria-labelledby="quick-heading">
          <Heading
            id="quick-heading"
            :level="2"
            variant="title"
            size="medium"
            >快捷入口</Heading
          >
          <ShortcutGrid :items="quickLinks" />
        </section>
      </div>

      <aside class="content-flow">
        <section
          class="content-flow-small"
          aria-labelledby="connections-heading"
        >
          <Heading
            id="connections-heading"
            :level="2"
            variant="title"
            size="medium"
            >外部连接</Heading
          >
          <Card variant="outlined">
            <template #content>
              <List v-if="connections === undefined">
                <ListItem>连接状态未知</ListItem>
              </List>
              <List v-else-if="externalConnections.length">
                <RouterLink
                  v-for="bot in externalConnections"
                  :key="`${bot.adapter}:${bot.id}`"
                  to="/extensions/adapters"
                  custom
                  v-slot="{ href, navigate }"
                >
                  <ListAction :href="href" @click="navigate">
                    {{ bot.adapter }}
                    <template #supporting-text>{{ bot.id }}</template>
                    <template #trailing>
                      <span class="overview-trailing">
                        <Chip>已连接</Chip>
                        <Icon name="chevron_right" />
                      </span>
                    </template>
                  </ListAction>
                </RouterLink>
              </List>
              <List v-else>
                <RouterLink
                  to="/extensions/adapters"
                  custom
                  v-slot="{ href, navigate }"
                >
                  <ListAction :href="href" @click="navigate">
                    接入外部平台
                    <template #trailing>
                      <span class="overview-trailing">
                        <Chip>{{
                          webchatConnections.length ? "仅 WebChat" : "未连接"
                        }}</Chip>
                        <Icon name="chevron_right" />
                      </span>
                    </template>
                  </ListAction>
                </RouterLink>
              </List>
            </template>
          </Card>
        </section>

        <section class="content-flow-small" aria-labelledby="system-heading">
          <Heading
            id="system-heading"
            :level="2"
            variant="title"
            size="medium"
            >系统信息</Heading
          >
          <Card variant="outlined">
            <template #content>
              <Descriptions
                :columns="1"
                layout="inline"
                :items="systemItems"
              />
            </template>
          </Card>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.run-overview {
  max-inline-size: 72rem;
}
.overview-columns {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(16rem, 1fr);
  gap: var(--md-sys-spacing-32);
  align-items: start;
}
.overview-trailing {
  display: inline-flex;
  align-items: center;
  gap: var(--md-sys-spacing-4);
}
@media (max-width: 1199.98px) {
  .overview-columns {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
