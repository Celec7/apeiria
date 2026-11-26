<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from "vue";
import { useApplication } from "@/shared/application";
import { useEditor } from "@/shared/drafts";
import { useRestart } from "@/shared/restart";
import { useSettingsSession } from "@/shared/settings/session";
import { createWebToolsApi } from "@/features/webtools/api";
import { providerLabels } from "@/features/webtools/providers";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { Select, type SelectOption } from "@/components/yam3x/select";
import SettingsActionBar from "@/shared/components/settings/SettingsActionBar.vue";
import type { SettingsActionState } from "@/shared/components/settings/settings.types";
import { equal } from "@/shared/lib/equal";
import type {
  WebConnectionTest,
  WebProvider,
  WebSettings,
  WebSettingsUpdate,
  WebSettingsView,
} from "@/features/webtools/types";

const app = useApplication();
const webToolsApi = createWebToolsApi(app);
const restart = useRestart();
const secrets = ref<Partial<Record<WebProvider, string>>>({});
const cleared = ref<Partial<Record<WebProvider, boolean>>>({});
const testResult = ref<WebConnectionTest>();
const lifetime = new AbortController();
const providerNames: WebProvider[] = ["deepseek", "tavily", "exa", "jina"];
const credentialDirty = computed(
  () =>
    Object.keys(secrets.value).length > 0 ||
    Object.values(cleared.value).some(Boolean),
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
  load,
  save,
  reconcile,
  adoptObserved,
  rebase,
  discard: discardSettings,
} = useSettingsSession<WebSettingsView, WebSettings>({
  read: (signal) => webToolsApi.readSettings(signal),
  save: (value, expectedRevision, signal) => {
    const credential_updates: WebSettingsUpdate["credential_updates"] = {};
    for (const provider of providerNames) {
      if (secrets.value[provider])
        credential_updates[provider] = {
          action: "replace",
          secret: secrets.value[provider],
        };
      else if (cleared.value[provider])
        credential_updates[provider] = { action: "clear" };
    }
    return webToolsApi.saveSettings(
      {
        expected_revision: expectedRevision,
        settings: value,
        credential_updates,
      },
      signal,
    );
  },
  clone: (value) => structuredClone(value.settings),
  equal,
  revision: (value) => value.revision,
  saveNotice: (value) =>
    value.applied === false ? "设置已保存，重启后生效。" : "设置已保存。",
  extraDirty: () => credentialDirty.value,
  onAdopted: () => {
    secrets.value = {};
    cleared.value = {};
  },
  readErrorMessage: "网页设置无法读取",
  saveErrorMessage: "网页设置保存结果未确认",
});
const searchOptions: SelectOption[] = [
  { value: "", label: "选择搜索服务", disabled: true },
  { value: "deepseek", label: "DeepSeek" },
  { value: "tavily", label: "Tavily" },
  { value: "exa", label: "Exa" },
];
const readerOptions: SelectOption[] = [
  { value: "", label: "选择阅读服务", disabled: true },
  { value: "deepseek", label: "DeepSeek" },
  { value: "tavily", label: "Tavily" },
  { value: "exa", label: "Exa" },
  { value: "jina", label: "Jina Reader" },
];
const searchSelection = computed({
  get: () => settings.value?.search_provider ?? "",
  set: (value: string) => {
    if (settings.value) {
      settings.value.search_provider = (value ||
        null) as WebSettings["search_provider"];
      if (value)
        settings.value.providers[value as WebProvider] ??= { enabled: true };
    }
  },
});
const readerSelection = computed({
  get: () => settings.value?.reader_provider ?? "",
  set: (value: string) => {
    if (settings.value) {
      settings.value.reader_provider = (value || null) as WebProvider | null;
      if (value)
        settings.value.providers[value as WebProvider] ??= { enabled: true };
    }
  },
});
const searchProviderEnabled = computed({
  get: () => {
    const provider = settings.value?.search_provider;
    return provider
      ? (settings.value?.providers[provider]?.enabled ?? false)
      : false;
  },
  set: (enabled: boolean) => {
    const provider = settings.value?.search_provider;
    if (!provider || !settings.value) return;
    settings.value.providers[provider] = { enabled };
  },
});
const readerProviderEnabled = computed({
  get: () => {
    const provider = settings.value?.reader_provider;
    return provider
      ? (settings.value?.providers[provider]?.enabled ?? false)
      : false;
  },
  set: (enabled: boolean) => {
    const provider = settings.value?.reader_provider;
    if (!provider || !settings.value) return;
    settings.value.providers[provider] = { enabled };
  },
});
const canTestSearch = computed(
  () =>
    !dirty.value &&
    baseline.value?.applied === true &&
    !!settings.value?.enabled &&
    !!settings.value.search_provider,
);
const canTestRead = computed(
  () =>
    !dirty.value &&
    baseline.value?.applied === true &&
    !!settings.value?.enabled &&
    !!settings.value.reader_provider,
);
const actionState = computed<SettingsActionState>(() => {
  if (observed.value) return "observed";
  if (blocked.value) return "blocked";
  if (dirty.value) return "dirty";
  if (baseline.value?.applied === false) return "pending";
  if (baseline.value?.applied === null) return "unknown";
  return "clean";
});

function discard() {
  discardSettings();
  secrets.value = {};
  cleared.value = {};
}

function clearCredential(provider: WebProvider) {
  secrets.value[provider] = "";
  cleared.value[provider] = true;
}

async function test(action: "search" | "read") {
  if (dirty.value || busy.value) return;
  busy.value = true;
  error.value = "";
  testResult.value = undefined;
  try {
    testResult.value = await webToolsApi.testConnection(
      action,
      lifetime.signal,
    );
    if (!lifetime.signal.aborted) notice.value = "连接测试完成。";
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "连接测试失败";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

useEditor({
  title: "网页服务设置",
  dirty: () => dirty.value,
  save,
  discard,
});

onMounted(() => void load());
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <div class="webtools-page content-flow">
    <header class="webtools-heading">
      <div class="content-flow-small">
        <Heading :level="2" variant="title" size="large">网页服务</Heading>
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
      >{{ error || "文件版本已变更" }}</InlineMessage
    >
    <p v-if="loading" role="status" class="type-body-medium">
      正在读取网页设置…
    </p>
    <template v-if="settings && baseline">
      <Checkbox
        v-model="settings.enabled"
        label="启用网页搜索与阅读"
        :disabled="busy"
      />
      <div class="webtools-grid">
        <section class="webtools-card content-flow-small">
          <Heading :level="2" variant="title" size="medium">搜索连接</Heading>
          <FormField float-label="always" label="搜索服务" width="100%">
            <Select
              v-model="searchSelection"
              :options="searchOptions"
              :disabled="busy"
            />
          </FormField>
          <Checkbox
            v-model="searchProviderEnabled"
            label="启用所选搜索服务"
            :disabled="busy || !settings.search_provider"
          />
          <Button
            variant="outlined"
            :disabled="!canTestSearch || busy"
            @click="test('search')"
            >测试搜索</Button
          >
        </section>
        <section class="webtools-card content-flow-small">
          <Heading :level="2" variant="title" size="medium">阅读连接</Heading>
          <FormField float-label="always" label="阅读服务" width="100%">
            <Select
              v-model="readerSelection"
              :options="readerOptions"
              :disabled="busy"
            />
          </FormField>
          <Checkbox
            v-model="readerProviderEnabled"
            label="启用所选阅读服务"
            :disabled="busy || !settings.reader_provider"
          />
          <Button
            variant="outlined"
            :disabled="!canTestRead || busy"
            @click="test('read')"
            >测试阅读</Button
          >
        </section>
      </div>
      <section class="webtools-credentials content-flow-small">
        <Heading :level="2" variant="title" size="medium">服务凭据</Heading>
        <FormField
          v-for="provider in providerNames"
          :key="provider"
          float-label="always"
          :label="providerLabels[provider]"
          width="100%"
        >
          <input
            v-model="secrets[provider]"
            type="password"
            :name="`${provider}-secret`"
            autocomplete="new-password"
            :placeholder="
              baseline.credentials[provider] ? '已配置，留空以保留' : '未配置'
            "
            :disabled="busy"
            @input="cleared[provider] = false"
          />
          <template #supporting-text>
            <span>{{
              baseline.credentials[provider]
                ? "已保存密钥"
                : provider === "jina"
                  ? "可选密钥"
                  : "未配置密钥"
            }}</span>
            <Button
              v-if="baseline.credentials[provider]"
              variant="text"
              size="small"
              :disabled="busy"
              @click="clearCredential(provider)"
              >清除</Button
            >
          </template>
        </FormField>
      </section>
      <InlineMessage v-if="testResult" tone="success" announcement="polite">
        {{ testResult.action === "search" ? "搜索" : "阅读" }}连接正常（{{
          providerLabels[testResult.provider]
        }}，{{ testResult.results ?? testResult.characters
        }}{{ testResult.action === "search" ? " 条结果" : " 字符" }}）。
      </InlineMessage>
      <SettingsActionBar
        v-if="actionState !== 'clean'"
        :state="actionState"
        :busy="busy"
        :can-save="canSave"
        :can-discard="canDiscard"
        :can-restart="actionState === 'pending'"
        @save="save()"
        @discard="discard"
        @reconcile="reconcile"
        @adopt-observed="adoptObserved"
        @rebase="rebase"
        @restart="restart.requestReview"
      />
    </template>
  </div>
</template>

<style scoped>
.webtools-heading,
.webtools-grid {
  display: flex;
  gap: var(--md-sys-spacing-16);
}

.webtools-heading {
  align-items: flex-start;
  justify-content: space-between;
}

.webtools-grid {
  align-items: flex-start;
}

.webtools-card {
  flex: 1 1 20rem;
  min-width: 0;
  padding: var(--md-sys-spacing-24);
  border: 1px solid var(--md-sys-color-outline-variant);
  border-radius: var(--md-sys-shape-corner-large, 16px);
}

.webtools-credentials {
  max-width: 48rem;
}

@media (max-width: 839.98px) {
  .webtools-heading,
  .webtools-grid {
    flex-direction: column;
  }
}
</style>
