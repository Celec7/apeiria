<script setup lang="ts">
import {
  computed,
  inject,
  onMounted,
  onScopeDispose,
  ref,
  toRaw,
  watch,
} from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useApplication } from "@/shared/application";
import { createAgentChannelSettingsApi } from "@/features/agent/channel-settings-api";
import { draftsKey, useEditor } from "@/shared/drafts";
import {
  createMessagingChannelsApi,
  type Channel,
} from "@/features/messaging/public";
import {
  HttpError,
  isRevisionConflict,
  isUnconfirmedWrite,
} from "@/shared/http";
import { equal } from "@/shared/lib/equal";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { Select, type SelectOption } from "@/components/yam3x/select";
import type {
  AttentionOverride,
  ChannelAttentionView,
} from "@/features/agent/types";

const app = useApplication();
const agentChannelsApi = createAgentChannelSettingsApi(app);
const messagingChannelsApi = createMessagingChannelsApi(app);
const route = useRoute();
const router = useRouter();
const drafts = inject(draftsKey)!;
const channels = ref<Channel[]>([]);
const more = ref(true);
const listBusy = ref(false);
const listError = ref("");
const baseline = ref<ChannelAttentionView>();
const draft = ref<AttentionOverride>();
const busy = ref(false);
const loading = ref(false);
const blocked = ref(false);
const error = ref("");
const notice = ref("");
const lifetime = new AbortController();
let reading: AbortController | undefined;
const selected = computed(() => String(route.params.channel || "none"));
const returnTo = computed(() => {
  const value = route.query.returnTo;
  return typeof value === "string" && /^\/ai\/records(?:\/|$)/.test(value)
    ? value
    : "";
});
const channelPinned = computed(() => !!returnTo.value);
const dirty = computed(
  () =>
    !!draft.value &&
    !!baseline.value &&
    !equal(draft.value, baseline.value.configuration.overrides),
);
const channelOptions = computed<SelectOption[]>(() => [
  { value: "none", label: "选择会话", disabled: true },
  ...channels.value.map((channel) => ({
    value: String(channel.id),
    label: `#${channel.id} · ${channel.platform} · ${channel.kind} · ${channel.target}`,
  })),
  ...(selected.value !== "none" &&
  !channels.value.some((item) => String(item.id) === selected.value)
    ? [{ value: selected.value, label: `会话 #${selected.value}` }]
    : []),
]);
const channelSelection = computed({
  get: () => selected.value,
  set: (value: string) => {
    if (!channelPinned.value && value !== "none")
      void router.push(`/ai/settings/groups/channels/${value}`);
  },
});
const proactive = computed({
  get: () =>
    draft.value?.proactive === null
      ? "follow"
      : draft.value?.proactive
        ? "on"
        : "off",
  set: (value: string) => {
    if (draft.value)
      draft.value.proactive = value === "follow" ? null : value === "on";
  },
});
const proactiveOptions: SelectOption[] = [
  { value: "follow", label: "跟随全局" },
  { value: "on", label: "开启" },
  { value: "off", label: "关闭" },
];
const followTalk = computed({
  get: () => draft.value?.talkativeness === null,
  set: (value: boolean) => {
    if (draft.value)
      draft.value.talkativeness = value
        ? null
        : (baseline.value?.effective.talkativeness ?? 0.5);
  },
});

/** Adopt a confirmed resource without changing the global configuration draft. */
function adopt(value: ChannelAttentionView) {
  baseline.value = value;
  draft.value = structuredClone(value.configuration.overrides);
  blocked.value = false;
}

/** Page existing Messaging conversations without creating new destinations. */
async function loadChannels() {
  if (listBusy.value) return;
  listBusy.value = true;
  listError.value = "";
  try {
    const after = channels.value.at(-1)?.id ?? 0;
    const page = await messagingChannelsApi.readDirectory(
      { after, limit: 50 },
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return;
    channels.value.push(...page);
    more.value = page.length === 50;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      listError.value =
        failure instanceof Error ? failure.message : "会话列表无法读取";
  } finally {
    if (!lifetime.signal.aborted) listBusy.value = false;
  }
}

/** Cancel an obsolete read and refuse results for a different selected scope. */
async function loadPolicy() {
  reading?.abort();
  baseline.value = undefined;
  draft.value = undefined;
  error.value = "";
  notice.value = "";
  blocked.value = false;
  if (selected.value === "none") {
    loading.value = false;
    return;
  }
  const channel = selected.value;
  const controller = new AbortController();
  reading = controller;
  loading.value = true;
  try {
    const value = await agentChannelsApi.readAttention(
      channel,
      controller.signal,
    );
    if (!controller.signal.aborted && selected.value === channel) {
      if (value.configuration.channel_id !== Number(channel))
        throw new Error("会话设置的响应范围不一致");
      adopt(value);
    }
  } catch (failure) {
    if (!controller.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "会话参与设置无法读取";
  } finally {
    if (!controller.signal.aborted) loading.value = false;
  }
}

/** Save one revision once and require reconciliation after an uncertain write. */
async function save(): Promise<boolean> {
  if (
    !baseline.value ||
    !draft.value ||
    busy.value ||
    loading.value ||
    blocked.value
  )
    return false;
  if (!dirty.value) return true;
  const talk = draft.value.talkativeness;
  if (talk !== null && (!Number.isFinite(talk) || talk < 0 || talk > 1)) {
    error.value = "参与积极度需要是 0–1 之间的数字。";
    return false;
  }
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const channel = baseline.value.configuration.channel_id;
    const value = await agentChannelsApi.saveAttention(
      channel,
      baseline.value.configuration.revision,
      draft.value,
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return false;
    adopt(value);
    notice.value = "已保存，将用于下一次关注机会。";
    return true;
  } catch (failure) {
    if (!lifetime.signal.aborted) {
      blocked.value = !(failure instanceof HttpError && failure.status === 422);
      error.value = isRevisionConflict(failure)
        ? "会话设置已被修改。请重新读取后再保存。"
        : blocked.value || isUnconfirmedWrite(failure)
          ? "保存结果未确认。请重新读取核对，当前草稿不会自动重发。"
          : failure instanceof Error
            ? failure.message
            : "会话设置无法保存";
    }
    return false;
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

/** Restore only this conversation's saved local choices. */
function discard() {
  if (baseline.value)
    draft.value = structuredClone(
      toRaw(baseline.value.configuration.overrides),
    );
  error.value = "";
  notice.value = "已恢复当前已保存的会话设置。";
}

/** Reconcile with durable state after the normal draft decision. */
async function reload() {
  if (busy.value || !(await drafts.leave())) return;
  await loadPolicy();
}
useEditor({ title: "单独会话设置", dirty: () => dirty.value, save, discard });
watch(
  () => route.params.channel,
  () => void loadPolicy(),
  { immediate: true },
);
onMounted(() => {
  if (!channelPinned.value) void loadChannels();
});
onScopeDispose(() => {
  lifetime.abort();
  reading?.abort();
});
</script>

<template>
  <div class="agent-page content-flow">
    <header v-if="returnTo" class="agent-heading">
      <RouterLink class="agent-model-link" :to="returnTo">返回记录</RouterLink>
    </header>
    <section class="content-flow-small">
      <FormField label="会话" float-label="always" width="100%">
        <Select
          v-model="channelSelection"
          :options="channelOptions"
          searchable
          :disabled="busy || channelPinned"
        />
      </FormField>
      <InlineMessage v-if="listError" tone="error" announcement="polite">{{
        listError
      }}</InlineMessage>
      <Button
        v-if="!channelPinned && (more || listError)"
        variant="text"
        :disabled="listBusy"
        @click="loadChannels"
        >{{
          listBusy ? "正在读取…" : listError ? "重试会话" : "更多会话"
        }}</Button
      >
    </section>
    <p v-if="loading" role="status">正在读取会话设置…</p>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <InlineMessage v-if="notice" tone="info">{{ notice }}</InlineMessage>
    <template v-if="baseline && draft">
      <section class="agent-section content-flow-small">
        <Heading :level="2" variant="title" size="medium">本会话覆盖</Heading>
        <FormField label="主动参与" float-label="always" width="100%">
          <Select
            v-model="proactive"
            :options="proactiveOptions"
            :disabled="busy"
          />
        </FormField>
        <Checkbox
          v-model="followTalk"
          label="跟随全局参与积极度"
          :disabled="busy"
        />
        <FormField
          v-if="!followTalk"
          label="本会话参与积极度（0–1）"
          float-label="always"
          width="100%"
        >
          <input
            v-model.number="draft.talkativeness"
            name="channel_talkativeness"
            type="number"
            min="0"
            max="1"
            step="0.1"
            :disabled="busy"
          />
        </FormField>
        <p class="type-body-small color-on-surface-variant">
          当前全局：主动参与{{
            baseline.defaults.proactive ? "开启" : "关闭"
          }}，参与积极度
          {{
            baseline.defaults.talkativeness
          }}。全局设置修改后需重启，才会改变这里的跟随值。
        </p>
        <p class="type-body-medium">
          当前已保存的有效设置：主动参与{{
            baseline.effective.proactive ? "开启" : "关闭"
          }}，参与积极度 {{ baseline.effective.talkativeness }}。
        </p>
        <p class="type-body-small color-on-surface-variant">
          保存后用于下一次关注机会，已开始的判断和执行保持原策略。关闭主动参与仍保留
          @、引用及明确请求入口。
        </p>
      </section>
      <footer class="agent-actions">
        <Button
          variant="filled"
          :disabled="busy || blocked || !dirty"
          @click="save"
          >{{ busy ? "正在保存…" : "保存设置" }}</Button
        >
        <Button v-if="dirty" variant="text" :disabled="busy" @click="discard"
          >取消更改</Button
        >
        <Button variant="text" :disabled="busy" @click="reload"
          >重新读取</Button
        >
      </footer>
    </template>
    <Button
      v-else-if="error"
      variant="text"
      :disabled="loading"
      @click="loadPolicy"
      >重新读取</Button
    >
  </div>
</template>
