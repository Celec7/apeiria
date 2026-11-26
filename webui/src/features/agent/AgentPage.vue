<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import {
  createAgentPersonasApi,
  type PersonaSelection,
} from "@/features/agent/personas-api";
import { useInjectedAgentSettingsSession } from "@/features/agent/settings-session";
import AdvancedExecutionSettings from "@/features/agent/AdvancedExecutionSettings.vue";
import AgentModelSelect from "@/features/agent/AgentModelSelect.vue";
import ParticipationSettings from "@/features/agent/ParticipationSettings.vue";
import { useApplication } from "@/shared/application";
import { useRestart } from "@/shared/restart";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction } from "@/components/yam3x/list";

const app = useApplication();
const personasApi = createAgentPersonasApi(app);
const restart = useRestart();
const props = withDefaults(
  defineProps<{ section?: "all" | "reply" | "participation" | "advanced" }>(),
  { section: "all" },
);
const returnTo = computed(() =>
  props.section === "advanced"
    ? "/ai/settings/advanced"
    : props.section === "participation"
      ? "/ai/settings/groups"
      : "/ai/settings/reply",
);
const showReply = computed(
  () => props.section === "all" || props.section === "reply",
);
const showParticipation = computed(
  () => props.section === "all" || props.section === "participation",
);
const showAdvanced = computed(
  () => props.section === "all" || props.section === "advanced",
);
const {
  baseline,
  draft: settings,
  dirty,
  loading,
  busy,
  error,
  notice,
  blocked,
  observed,
  canSave,
  canDiscard,
  save,
  reconcile,
  adoptObserved,
  rebase,
  discard,
} = useInjectedAgentSettingsSession();
const defaultPersona = ref<PersonaSelection>();
const personaLoading = ref(false);
const personaError = ref("");
const lifetime = new AbortController();
const agentRuntimeStatus = computed(() => {
  const enabled = baseline.value?.running_settings?.enabled;
  return enabled === undefined
    ? "当前生效状态暂不可核对"
    : `当前生效：AI 回复已${enabled ? "启用" : "关闭"}`;
});
const modelsReady = computed(
  () =>
    !!baseline.value?.models_enabled &&
    !!baseline.value.models.some((model) => model.available),
);
const enabledChangePending = computed(
  () =>
    !!baseline.value?.running_settings &&
    baseline.value.applied === false &&
    baseline.value.settings.enabled !== baseline.value.running_settings.enabled,
);
const defaultPersonaLabel = computed(() =>
  personaLoading.value
    ? "正在读取…"
    : personaError.value
      ? "暂不可读取"
      : (defaultPersona.value?.persona.title ?? "未设置"),
);
const modelManagementRoute = computed(() => ({
  path: "/ai/models",
  query: {
    ...(settings.value?.model
      ? {
          supplier: settings.value.model.supplier,
          model: settings.value.model.model,
        }
      : {}),
    returnTo: returnTo.value,
  },
}));
const modelManagementLabel = computed(() => {
  if (!baseline.value?.models_enabled) return "配置模型服务";
  if (!baseline.value.models.some((model) => model.available))
    return "添加或启用模型";
  return settings.value?.model ? "查看连接并测试" : "";
});

/** Load the default persona from the personas owner. */
async function loadDefaultPersona(): Promise<void> {
  personaLoading.value = true;
  personaError.value = "";
  try {
    const value = await personasApi.readDefault(lifetime.signal);
    if (!lifetime.signal.aborted) defaultPersona.value = value;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      personaError.value =
        failure instanceof Error ? failure.message : "默认人格无法读取";
  } finally {
    if (!lifetime.signal.aborted) personaLoading.value = false;
  }
}

watch(showReply, (visible) => {
  if (visible && !defaultPersona.value && !personaLoading.value)
    void loadDefaultPersona();
});

onMounted(() => {
  if (showReply.value) void loadDefaultPersona();
});
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <div class="agent-page content-flow">
    <header class="agent-heading">
      <div class="agent-actions">
        <Button
          v-if="dirty"
          variant="text"
          :disabled="!canDiscard"
          @click="discard"
          >取消更改</Button
        >
        <Button
          variant="filled"
          :disabled="busy || loading || !canSave"
          @click="save()"
        >
          {{
            busy
              ? "正在保存…"
              : baseline?.applied === false
                ? "保存设置"
                : "保存"
          }}
        </Button>
        <Button
          v-if="blocked && !observed"
          variant="text"
          :disabled="busy"
          @click="reconcile"
        >
          读取版本
        </Button>
      </div>
    </header>

    <InlineMessage
      v-if="error && !blocked && !observed"
      tone="error"
      announcement="polite"
      >{{ error }}</InlineMessage
    >
    <InlineMessage v-if="notice" tone="info">{{ notice }}</InlineMessage>
    <InlineMessage
      v-if="blocked || observed"
      tone="warning"
      announcement="polite"
    >
      {{ error || "文件版本已变更" }}
      <template #actions>
        <Button
          v-if="observed"
          variant="outlined"
          :disabled="busy"
          @click="adoptObserved"
          >采用文件</Button
        >
        <Button
          v-if="observed"
          variant="text"
          :disabled="busy"
          @click="rebase"
          >保留草稿</Button
        >
      </template>
    </InlineMessage>
    <InlineMessage
      v-if="baseline && !modelsReady"
      tone="info"
      title="模型服务尚未就绪"
    >
      <template #actions>
        <RouterLink
          :to="modelManagementRoute"
          custom
          v-slot="{ href, navigate }"
        >
          <Button variant="text" :disabled="busy" :href="href" @click="navigate"
            >配置模型</Button
          >
        </RouterLink>
      </template>
    </InlineMessage>
    <InlineMessage
      v-if="enabledChangePending && baseline?.running_settings"
      tone="warning"
      announcement="polite"
      title="Agent 状态待重启"
    >
      已保存：Agent {{ baseline.settings.enabled ? "已启用" : "已关闭" }}；
      当前进程：Agent
      {{
        baseline.running_settings.enabled ? "已启用" : "已关闭"
      }}。重启后应用。
      <template #actions>
        <Button variant="text" @click="restart.requestReview">立即重启</Button>
      </template>
    </InlineMessage>
    <InlineMessage
      v-else-if="baseline?.applied === false"
      tone="warning"
      announcement="polite"
      title="设置待重启"
    >
      当前进程仍使用保存前的 Agent 设置。
      <template #actions>
        <Button variant="text" @click="restart.requestReview">立即重启</Button>
      </template>
    </InlineMessage>
    <InlineMessage
      v-else-if="baseline?.applied === null"
      tone="warning"
      announcement="polite"
      title="无法核对当前进程设置"
    >
      下方显示已保存的 Agent 设置。
    </InlineMessage>
    <p v-if="loading" role="status" class="type-body-medium">
      正在读取 Agent 设置…
    </p>

    <template v-if="settings && baseline">
      <section
        v-if="showReply"
        class="agent-enable-section"
        aria-label="Agent 启用设置"
      >
        <Checkbox
          v-model="settings.enabled"
          label="启用 AI 回复"
          :disabled="busy"
        />
        <span
          class="agent-enable-runtime type-body-small color-on-surface-variant"
        >
          {{ agentRuntimeStatus }}
        </span>
      </section>

      <section
        v-if="showReply"
        class="agent-section content-flow-small"
        aria-labelledby="agent-reply-model-title"
      >
        <Heading
          id="agent-reply-model-title"
          :level="2"
          variant="title"
          size="medium"
        >
          模型
        </Heading>
        <FormField float-label="always" label="回复模型" width="100%">
          <AgentModelSelect
            v-model="settings.model"
            mode="required"
            :choices="baseline.models"
            :disabled="
              busy ||
              !baseline.models_enabled ||
              !baseline.models.some((model) => model.available)
            "
          />
        </FormField>
        <RouterLink
          v-if="modelManagementLabel"
          class="agent-model-link"
          :to="modelManagementRoute"
        >
          {{ modelManagementLabel }}
        </RouterLink>

        <List aria-label="人格设置">
          <RouterLink
            to="/ai/settings/reply/personas"
            custom
            v-slot="{ href, navigate }"
          >
            <ListAction :href="href" @click="navigate">
              默认人格
              <template #supporting-text>{{ defaultPersonaLabel }}</template>
            </ListAction>
          </RouterLink>
        </List>
      </section>

      <AdvancedExecutionSettings
        v-if="showAdvanced"
        v-model:settings="settings"
        :busy="busy"
        :model-choices="baseline.models"
      />

      <ParticipationSettings
        v-if="showParticipation"
        v-model:settings="settings"
        :busy="busy"
        :model-choices="baseline.models"
      />
    </template>
  </div>
</template>
