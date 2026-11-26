<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { Button } from "@/components/yam3x/button";
import { Dialog } from "@/components/yam3x/dialog";
import { FormField } from "@/components/yam3x/form-field";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { Select } from "@/components/yam3x/select";
import { useApplication } from "@/shared/application";
import { createExtensionsApi } from "./api";
import type { InstallIntent, JobView, Kind, Source } from "./types";

const props = defineProps<{ kind: Kind }>();
const open = defineModel<boolean>("open", { default: false });
const emit = defineEmits<{ admitted: [job: JobView] }>();
const app = useApplication();
const api = createExtensionsApi(app);
const sourceKind = ref<"index" | "github" | "local" | "wheel">("index");
const target = ref("");
const localMode = ref<"copy" | "editable">("copy");
const busy = ref(false);
const error = ref("");
const lifetime = new AbortController();

const label = computed(() => (props.kind === "plugin" ? "插件" : "适配器"));
const canInstall = computed(
  () => !busy.value && target.value.trim().length > 0,
);

function source(): Source | undefined {
  const value = target.value.trim();
  if (!value) return undefined;
  if (sourceKind.value === "github") {
    const [repository, revision] = value.split("@", 2);
    return { kind: "github", repository, revision: revision || null };
  }
  if (sourceKind.value === "local")
    return { kind: "local", path: value, mode: localMode.value };
  if (sourceKind.value === "wheel") return { kind: "wheel", path: value };
  return { kind: "index", requirement: value };
}

async function install() {
  const value = source();
  if (!value) return;
  busy.value = true;
  error.value = "";
  try {
    const intent: InstallIntent = {
      kind: props.kind,
      source: value,
      enabled: true,
    };
    emit("admitted", await api.install(intent, lifetime.signal));
    open.value = false;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "安装未能开始";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

watch(open, (value) => {
  if (!value) return;
  error.value = "";
  sourceKind.value = "index";
  target.value = "";
});
</script>

<template>
  <Dialog
    v-model:open="open"
    :title="`从其他来源安装${label}`"
    description="商店之外的高级安装方式。"
    :dismiss-on-escape="!busy"
    :dismiss-on-click-outside="!busy"
  >
    <div class="content-flow-small">
      <FormField label="安装来源" float-label="always" width="100%">
        <Select
          v-model="sourceKind"
          :options="[
            { value: 'index', label: '包索引' },
            { value: 'github', label: 'GitHub' },
            { value: 'local', label: '本地项目' },
            { value: 'wheel', label: '本地 wheel' },
          ]"
        />
      </FormField>
      <FormField label="目标或路径" float-label="always" width="100%">
        <input
          v-model="target"
          name="extension-target"
          autocomplete="off"
          autocapitalize="none"
          spellcheck="false"
        />
      </FormField>
      <FormField
        v-if="sourceKind === 'local'"
        label="本地项目安装方式"
        float-label="always"
        width="100%"
      >
        <Select
          v-model="localMode"
          :options="[
            { value: 'copy', label: '复制安装' },
            { value: 'editable', label: '开发模式' },
          ]"
        />
      </FormField>
      <InlineMessage v-if="error" tone="error" announcement="polite">{{
        error
      }}</InlineMessage>
    </div>
    <template #actions>
      <Button variant="text" :disabled="busy" @click="open = false"
        >取消</Button
      >
      <Button :disabled="!canInstall" @click="install">
        {{ busy ? "正在提交…" : "安装" }}
      </Button>
    </template>
  </Dialog>
</template>
