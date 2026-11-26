<script setup lang="ts">
import { computed, ref, watchEffect } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import {
  ConfigurationEditorView,
  useConfigurationEditor,
} from "@/features/configuration/public";
import SettingsActionBar from "@/shared/components/settings/SettingsActionBar.vue";
import SettingsCatalog from "@/shared/components/settings/SettingsCatalog.vue";
import SettingsSection from "@/shared/components/settings/SettingsSection.vue";
import type {
  SettingsActionState,
  SettingsCard,
  SettingsGroup,
  SettingsStatusValue,
} from "@/shared/components/settings/settings.types";
import { equal } from "@/shared/lib/equal";

const props = defineProps<{
  section: string;
  module: string;
  displayName?: string;
  focusField?: string;
}>();

const route = useRoute();
const router = useRouter();
const selectedKeys = ref<string[]>([]);
const editor = useConfigurationEditor({
  section: () => props.section,
  module: () => props.module,
  displayName: () => props.displayName,
  visibleProperties: () => selectedKeys.value,
  focusField: () => props.focusField,
  preserveNavigation: (destination) =>
    destination.split(/[?#]/, 1)[0] === route.path,
});
const properties = computed(
  () => editor.baseline.value?.schema?.properties ?? {},
);
const keys = computed(() => Object.keys(properties.value));
const selectedId = computed(() => {
  if (keys.value.length <= 1) return keys.value[0] ?? "";
  const requested = route.query.section;
  if (typeof requested === "string" && keys.value.includes(requested))
    return requested;
  const field = props.focusField;
  if (!field) return "";
  return (
    keys.value.find(
      (key) =>
        field === key ||
        field.startsWith(`${key}/`) ||
        field.includes(`/${key}/`) ||
        field.endsWith(`/${key}`),
    ) ?? ""
  );
});
const selectedTitle = computed(() =>
  selectedId.value
    ? properties.value[selectedId.value]?.title || selectedId.value
    : "",
);
const showCatalog = computed(() => keys.value.length > 1 && !selectedId.value);
const groups = computed<SettingsGroup[]>(() => [
  {
    items: keys.value.map((key) => ({
      id: key,
      title: properties.value[key]?.title || key,
      icon: "tune",
      status: statusFor(key),
    })),
  },
]);
const actionState = computed<SettingsActionState>(() => {
  if (editor.observed.value) return "observed";
  if (editor.blocked.value) return "blocked";
  if (editor.dirty.value) return "dirty";
  return "clean";
});

watchEffect(() => {
  selectedKeys.value =
    keys.value.length > 1 && selectedId.value ? [selectedId.value] : [];
});

function openSection(item: SettingsCard) {
  const query = { ...route.query };
  delete query.field;
  query.section = item.id;
  void router.push({ path: route.path, query });
}

function statusFor(key: string): SettingsStatusValue | undefined {
  const saved = editor.baseline.value;
  if (!saved || !editor.dirty.value) return undefined;
  if (editor.mode.value === "yaml")
    return { label: "已修改", tone: "modified" };
  return !equal(editor.values.value[key], saved.values?.[key])
    ? { label: "已修改", tone: "modified" }
    : undefined;
}
</script>

<template>
  <template v-if="showCatalog">
    <InlineMessage
      v-if="editor.error.value && !editor.blocked.value"
      tone="error"
      announcement="polite"
      >{{ editor.error.value }}</InlineMessage
    >
    <InlineMessage v-if="editor.notice.value" tone="info">{{
      editor.notice.value
    }}</InlineMessage>
    <InlineMessage
      v-if="editor.blocked.value || editor.observed.value"
      tone="warning"
      announcement="polite"
      >{{ editor.error.value || "文件版本已变更" }}</InlineMessage
    >
    <LoadingIndicator
      v-if="editor.busy.value && !editor.baseline.value"
      aria-label="读取配置"
    />
    <SettingsCatalog
      v-else-if="editor.baseline.value"
      :groups="groups"
      label="配置"
      @select="openSection"
    />
    <SettingsActionBar
      v-if="actionState !== 'clean'"
      :state="actionState"
      :busy="editor.busy.value"
      :can-save="!editor.busy.value"
      :can-discard="!editor.busy.value"
      @save="editor.save()"
      @discard="editor.discard()"
      @reconcile="editor.reconcile()"
      @adopt-observed="editor.adoptObserved()"
      @rebase="editor.rebase()"
    />
  </template>
  <SettingsSection
    v-else-if="keys.length > 1 && selectedId"
    :back-to="route.path"
    back-label="配置列表"
  >
    <Heading :level="2" variant="title" size="medium">{{
      selectedTitle
    }}</Heading>
    <ConfigurationEditorView :editor="editor" yaml-action />
  </SettingsSection>
  <ConfigurationEditorView v-else :editor="editor" yaml-action />
</template>
