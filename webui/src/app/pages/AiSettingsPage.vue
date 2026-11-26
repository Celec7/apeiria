<script setup lang="ts">
import { computed, onMounted, provide } from "vue";
import { RouterLink, RouterView, useRoute } from "vue-router";
import { Button } from "@/components/yam3x/button";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import SettingsActionBar from "@/shared/components/settings/SettingsActionBar.vue";
import SettingsCatalog from "@/shared/components/settings/SettingsCatalog.vue";
import type {
  SettingsActionState,
  SettingsGroup,
  SettingsStatusValue,
} from "@/shared/components/settings/settings.types";
import { useApplication } from "@/shared/application";
import { useResource } from "@/shared/composables/useResource";
import { useEditor } from "@/shared/drafts";
import { equal } from "@/shared/lib/equal";
import { useRestart } from "@/shared/restart";
import { createWebToolsApi } from "@/features/webtools/api";
import {
  agentSettingsSessionKey,
  useAgentSettingsSession,
} from "@/features/agent/settings-session";
import type { AgentSettings } from "@/features/agent/types";

const route = useRoute();
const restart = useRestart();
const session = useAgentSettingsSession();
provide(agentSettingsSessionKey, session);
const webToolsApi = createWebToolsApi(useApplication());
const {
  value: webSettings,
  error: webError,
  reload: reloadWeb,
} = useResource((signal) => webToolsApi.readSettings(signal), {
  errorMessage: "网页工具设置无法读取",
});
const isRoot = computed(() => route.path === "/ai/settings");
const title = computed(() => String(route.meta.title ?? "AI 设置"));

useEditor({
  get title() {
    return title.value;
  },
  dirty: () => session.dirty.value,
  save: session.save,
  discard: session.discard,
  preserveNavigation: (destination) => {
    const path = destination.split(/[?#]/, 1)[0]!;
    return (
      path === "/ai/settings" ||
      path === "/ai/settings/reply" ||
      path === "/ai/settings/groups" ||
      path === "/ai/settings/advanced" ||
      path.startsWith("/ai/models")
    );
  },
});

function changed(keys: (keyof AgentSettings)[]): boolean {
  const saved = session.baseline.value?.settings;
  const current = session.draft.value;
  if (!saved || !current) return false;
  return keys.some((key) => !equal(current[key], saved[key]));
}

const replyChanged = computed(() => changed(["enabled", "model"]));
const groupsChanged = computed(() =>
  changed(["attention", "debounce_seconds", "max_wait_seconds"]),
);
const advancedChanged = computed(() =>
  changed([
    "context_mode",
    "allow_mention_all",
    "review_model",
    "judgment_enabled",
    "judgment_model",
    "watchdog_model",
    "watchdog_interval_steps",
    "timeout",
    "max_steps",
    "shutdown_timeout",
  ]),
);

function agentStatus(
  changedValue: boolean,
  enabled?: boolean,
): SettingsStatusValue | undefined {
  if (changedValue) return { label: "已修改", tone: "modified" };
  if (enabled === undefined) return undefined;
  return {
    label: enabled ? "已启用" : "已关闭",
    tone: enabled ? "enabled" : "disabled",
  };
}

const webStatus = computed<SettingsStatusValue | undefined>(() => {
  const view = webSettings.value;
  if (!view) return undefined;
  if (view.applied === false) return { label: "待重启", tone: "pending" };
  if (view.applied === null) return { label: "状态未知", tone: "unknown" };
  return view.settings.enabled
    ? { label: "已启用", tone: "enabled" }
    : { label: "已关闭", tone: "disabled" };
});

const groups = computed<SettingsGroup[]>(() => [
  {
    title: "对话",
    items: [
      {
        id: "reply",
        title: "回复内容",
        summary: "回复模型与人格",
        icon: "chat_bubble",
        status: agentStatus(
          replyChanged.value,
          session.baseline.value?.settings.enabled,
        ),
        to: "/ai/settings/reply",
      },
      {
        id: "groups",
        title: "群聊与会话",
        summary: "参与判断与会话",
        icon: "forum",
        status: agentStatus(groupsChanged.value),
        to: "/ai/settings/groups",
      },
    ],
  },
  {
    title: "资料与工具",
    items: [
      {
        id: "memories",
        title: "记忆",
        summary: "对话记忆",
        icon: "bookmarks",
        status: { label: "只读", tone: "readonly" },
        to: "/ai/settings/references/memories",
      },
      {
        id: "history",
        title: "历史对话",
        summary: "对话记录",
        icon: "history",
        status: { label: "只读", tone: "readonly" },
        to: "/ai/settings/references/history",
      },
      {
        id: "web",
        title: "网页搜索与阅读",
        summary: "外部搜索与阅读",
        icon: "search",
        status: webStatus.value,
        to: "/ai/settings/references/web",
      },
    ],
  },
  {
    title: "执行",
    items: [
      {
        id: "advanced",
        title: "高级执行设置",
        summary: "上下文与运行限制",
        icon: "tune",
        status: agentStatus(advancedChanged.value),
        to: "/ai/settings/advanced",
      },
    ],
  },
]);

const actionState = computed<SettingsActionState>(() => {
  if (session.observed.value) return "observed";
  if (session.blocked.value) return "blocked";
  if (session.dirty.value) return "dirty";
  const applied = session.baseline.value?.applied;
  if (applied === false) return "pending";
  if (applied === null) return "unknown";
  return "clean";
});

onMounted(() => {
  void session.load();
  void reloadWeb();
});
</script>

<template>
  <div class="content-flow">
    <template v-if="isRoot">
      <InlineMessage
        v-if="
          session.error.value &&
          !session.blocked.value &&
          !session.observed.value
        "
        tone="error"
        announcement="polite"
        >{{ session.error.value }}</InlineMessage
      >
      <InlineMessage v-if="session.notice.value" tone="info">{{
        session.notice.value
      }}</InlineMessage>
      <InlineMessage
        v-if="session.blocked.value || session.observed.value"
        tone="warning"
        announcement="polite"
        >{{ session.error.value || "文件版本已变更" }}</InlineMessage
      >
      <InlineMessage v-if="webError" tone="warning" announcement="polite">{{
        webError
      }}</InlineMessage>
      <LoadingIndicator v-if="session.loading.value" aria-label="读取 AI 设置" />
      <SettingsCatalog
        v-else-if="session.baseline.value"
        :groups="groups"
        label="AI 设置"
      />
      <SettingsActionBar
        v-if="actionState !== 'clean'"
        :state="actionState"
        :busy="session.busy.value"
        :can-save="session.canSave.value"
        :can-discard="session.canDiscard.value"
        :can-restart="actionState === 'pending'"
        @save="session.save"
        @discard="session.discard"
        @reconcile="session.reconcile"
        @adopt-observed="session.adoptObserved"
        @rebase="session.rebase"
        @restart="restart.requestReview"
      />
    </template>
    <div v-else class="ai-settings-detail">
      <div class="ai-settings-detail__back">
        <RouterLink to="/ai/settings" custom v-slot="{ href, navigate }">
          <Button variant="text" :href="href" @click="navigate">
            <template #icon><Icon name="arrow_back" /></template>返回
          </Button>
        </RouterLink>
      </div>
      <RouterView />
    </div>
  </div>
</template>

<style scoped>
.ai-settings-detail {
  display: grid;
  gap: var(--md-sys-spacing-16);
  min-inline-size: 0;
}

.ai-settings-detail__back {
  justify-self: start;
}
</style>
